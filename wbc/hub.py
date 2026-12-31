"""Hub access for wbc. LocalHub is complete; HFHub is written but never run in tests.

Repos: inbox, runs, results, board. A LocalHub root holds one folder per repo:
  <root>/<repo>/files/<path>          the repo's main tree
  <root>/<repo>/prs/<num>/files/...   the pull request's tree
  <root>/<repo>/prs/<num>/meta.json   {num, author, title, status, updated, sha, reason}
  <root>/<repo>/prs/<num>/comments.jsonl
  <root>/<repo>/log.jsonl             one line per commit to main
sha of a pull request = sha256 over sorted "<path>\\t<file sha256>\\n" lines.
Paths are relative POSIX paths; absolute paths, "..", backslashes and empty parts are refused.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")  # hundreds of lines of bars hide the one line that matters

REPOS = ("inbox", "runs", "results", "board")
_REPO_RE = re.compile(r"^[a-z0-9-]{1,40}$")


class HubError(Exception):
    pass


class Moved(HubError):
    """The repo got another commit since it was read: nothing was written. Read again and retry."""


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_rel(path: str) -> str:
    """Return path if it is a safe relative POSIX path, else raise HubError."""
    if not isinstance(path, str) or not path or "\\" in path or "\x00" in path:
        raise HubError(f"unsafe path {path!r}")
    if path.startswith("/") or re.match(r"^[A-Za-z]:", path):
        raise HubError(f"absolute path refused {path!r}")
    parts = path.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise HubError(f"unsafe path {path!r}")
    return path


def _check_repo(repo: str) -> str:
    if not isinstance(repo, str) or not _REPO_RE.match(repo):
        raise HubError(f"bad repo name {repo!r}")
    return repo


def tree_entries(root: Path) -> dict[str, str]:
    """Map relative path -> sha256 for every regular file under root (no symlinks followed)."""
    out: dict[str, str] = {}
    if not root.is_dir():
        return out
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        for name in sorted(filenames):
            full = Path(dirpath) / name
            if full.is_symlink() or not full.is_file():
                raise HubError(f"not a regular file: {full}")
            rel = full.relative_to(root).as_posix()
            out[safe_rel(rel)] = _file_sha256(full)
    return out


def tree_sha(entries: dict[str, str]) -> str:
    h = hashlib.sha256()
    for path in sorted(entries):
        h.update(f"{path}\t{entries[path]}\n".encode())
    return h.hexdigest()


def _copy_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    for rel, _ in tree_entries(src).items():
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src / rel, target)


class LocalHub:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    # helpers
    def _repo_dir(self, repo: str) -> Path:
        return self.root / _check_repo(repo)

    def _pr_dir(self, repo: str, num: int) -> Path:
        if not isinstance(num, int) or num < 1:
            raise HubError(f"bad pr number {num!r}")
        d = self._repo_dir(repo) / "prs" / str(num)
        if not (d / "meta.json").is_file():
            raise HubError(f"no pull request {repo}#{num}")
        return d

    def _meta(self, repo: str, num: int) -> dict:
        return json.loads((self._pr_dir(repo, num) / "meta.json").read_text())

    def _write_meta(self, repo: str, num: int, meta: dict) -> None:
        p = self._repo_dir(repo) / "prs" / str(num) / "meta.json"
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")
        os.replace(tmp, p)

    def _next_num(self, repo: str) -> int:
        d = self._repo_dir(repo) / "prs"
        nums = [int(p.name) for p in d.iterdir() if p.name.isdigit()] if d.is_dir() else []
        return max(nums, default=0) + 1

    # public API
    def open_pr(self, repo: str, src_dir, title: str, author: str) -> int:
        src = Path(src_dir)
        if not src.is_dir():
            raise HubError(f"not a folder: {src}")
        entries = tree_entries(src)
        num = self._next_num(repo)
        pr = self._repo_dir(repo) / "prs" / str(num)
        pr.mkdir(parents=True)
        _copy_tree(src, pr / "files")
        meta = {
            "num": num, "author": str(author), "title": str(title), "status": "open",
            "updated": _now(), "sha": tree_sha(entries), "reason": None,
        }
        self._write_meta(repo, num, meta)
        return num

    def update_pr(self, repo: str, num: int, src_dir) -> str:
        """Replace the pull request tree with src_dir (a new commit on the PR). Returns new sha."""
        src = Path(src_dir)
        meta = self._meta(repo, num)
        if meta["status"] != "open":
            raise HubError(f"pull request {repo}#{num} is {meta['status']}")
        _copy_tree(src, self._pr_dir(repo, num) / "files")
        meta["sha"] = tree_sha(tree_entries(src))
        meta["updated"] = _now()
        self._write_meta(repo, num, meta)
        return meta["sha"]

    def list_prs(self, repo: str) -> list[dict]:
        d = self._repo_dir(repo) / "prs"
        out = []
        if not d.is_dir():
            return out
        for p in sorted(d.iterdir(), key=lambda x: int(x.name) if x.name.isdigit() else 0):
            if p.name.isdigit() and (p / "meta.json").is_file():
                m = json.loads((p / "meta.json").read_text())
                out.append({k: m[k] for k in ("num", "author", "title", "sha", "status", "updated")})
        return out

    def download_pr(self, repo: str, num: int, sha: str, dest) -> None:
        meta = self._meta(repo, num)
        files = self._pr_dir(repo, num) / "files"
        entries = tree_entries(files)
        if tree_sha(entries) != meta["sha"]:
            raise HubError("pull request tree does not match its recorded sha")
        if sha != meta["sha"]:
            raise HubError(f"sha mismatch: asked {sha}, pull request is at {meta['sha']}")
        dest = Path(dest)
        dest.mkdir(parents=True, exist_ok=True)
        for rel in entries:
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(files / rel, target)

    def head(self, repo: str) -> str:
        """The revision of the main tree: changes with every commit."""
        log = self._repo_dir(repo) / "log.jsonl"
        return hashlib.sha256(log.read_bytes() if log.is_file() else b"").hexdigest()

    def commit(self, repo: str, files: dict, message: str, delete=(), parent: str | None = None) -> None:
        """Write {path_in_repo: local_path} into the repo main tree, delete listed paths.
        With parent, only if the repo is still at that revision."""
        if parent is not None and parent != self.head(repo):
            raise Moved(f"{repo} changed since it was read")
        base = self._repo_dir(repo) / "files"
        base.mkdir(parents=True, exist_ok=True)
        staged = {}
        for dst, local in files.items():
            staged[safe_rel(dst)] = Path(local)
            if not staged[dst].is_file():
                raise HubError(f"not a file: {local}")
        for dst in delete:
            safe_rel(dst)
        for dst, src in staged.items():
            target = base / dst
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target)
        for dst in delete:
            target = base / dst
            if target.is_file():
                target.unlink()
        with open(self._repo_dir(repo) / "log.jsonl", "a") as f:
            f.write(json.dumps({"at": _now(), "message": message, "written": sorted(staged),
                                "deleted": sorted(delete)}) + "\n")

    def read(self, repo: str, path: str, revision: str | None = None):
        if revision is not None and revision != self.head(repo):  # only the newest tree is kept here
            raise Moved(f"{repo} changed while it was read")
        target = self._repo_dir(repo) / "files" / safe_rel(path)
        return target.read_bytes() if target.is_file() else None

    def comments(self, repo: str, num: int) -> list[str]:
        """Our own comments on a pull request."""
        p = self._pr_dir(repo, num) / "comments.jsonl"
        return [json.loads(x)["text"] for x in p.read_text().splitlines()] if p.is_file() else []

    def comment(self, repo: str, num: int, text: str) -> None:
        d = self._pr_dir(repo, num)
        with open(d / "comments.jsonl", "a") as f:
            f.write(json.dumps({"at": _now(), "text": str(text)}) + "\n")

    def pr_url(self, repo: str, num: int) -> str:
        return f"{repo} #{num}"

    def close_pr(self, repo: str, num: int, reason: str) -> None:
        meta = self._meta(repo, num)
        meta["status"] = "closed"
        meta["reason"] = str(reason)
        meta["updated"] = _now()
        self._write_meta(repo, num, meta)


HF_WAIT = {"connect": 30.0, "read": 180.0, "write": 180.0, "pool": 60.0}


def _limit_waiting() -> None:
    """huggingface_hub waits forever when the server goes silent (the watcher hung on this on 2026-12-31). Every request without
    a time limit of its own gets one; a request that runs into it fails like any other network error and is tried again."""
    try:
        from huggingface_hub.utils import get_session  # lazy
    except ImportError:
        return
    client = get_session()
    hooks = getattr(client, "event_hooks", None)
    if hooks is None or _fill_limit in hooks.get("request", []):
        return
    client.event_hooks = {**hooks, "request": [*hooks.get("request", []), _fill_limit]}


def _fill_limit(request) -> None:
    own = request.extensions.get("timeout") or {}
    request.extensions = {**request.extensions, "timeout": {k: v if own.get(k) is None else own[k] for k, v in HF_WAIT.items()}}


class HFHub:
    """Hugging Face hub. Reading was tried on a public dataset; writing has never been tried. Chosen only with --hub hf:<owner>.

    Each repo is the dataset `<owner>/weightbench-<repo>`, only `board` is a static Space; huggingface_hub is imported lazily.
    """

    def __init__(self, owner: str):
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$", owner or ""):
            raise HubError(f"bad owner {owner!r}")
        self.owner = owner

    def _api(self):
        from huggingface_hub import HfApi  # lazy: not needed for LocalHub
        _limit_waiting()
        return HfApi()

    def _id(self, repo: str) -> str:
        return f"{self.owner}/weightbench-{_check_repo(repo)}"

    def whoami(self) -> str:
        return self._api().whoami()["name"]

    def pr_url(self, repo, num) -> str:
        return f"https://huggingface.co/datasets/{self._id(repo)}/discussions/{num}"

    def open_pr(self, repo, src_dir, title, author) -> int:
        api = self._api()
        commit = api.create_commit(
            repo_id=self._id(repo), repo_type=_kind(repo), operations=_ops(src_dir),
            commit_message=str(title), create_pr=True,
        )
        return int(str(commit.pr_num)) if getattr(commit, "pr_num", None) else 0

    def list_prs(self, repo) -> list[dict]:
        out, per_author = [], {}
        for d in self._api().get_repo_discussions(repo_id=self._id(repo), repo_type=_kind(repo),
                                                  discussion_type="pull_request"):
            if d.status not in ("open", "draft"):
                continue
            per_author[d.author] = per_author.get(d.author, 0) + 1
            if per_author[d.author] > 50:  # nobody can make us ask for hundreds of commits every minute
                continue
            sha = self._api().repo_info(self._id(repo), repo_type=_kind(repo), revision=f"refs/pr/{d.num}").sha
            out.append({"num": d.num, "author": d.author, "title": d.title, "sha": sha, "status": d.status,
                        "updated": str(d.created_at)})
        return out

    def download_pr(self, repo, num, sha, dest) -> None:
        from huggingface_hub import snapshot_download  # lazy
        _limit_waiting()
        if not re.fullmatch(r"[0-9a-f]{40}", sha or ""):
            raise HubError(f"bad commit id {sha!r}")
        now = self._api().repo_info(self._id(repo), repo_type=_kind(repo), revision=f"refs/pr/{int(num)}").sha
        if now != sha:
            raise HubError(f"pull request {num} moved on: {now[:10]} is newer than {sha[:10]}")
        def tree(rev):
            return {f.path: (f.blob_id, f.size) for f in self._api().list_repo_tree(self._id(repo), repo_type=_kind(repo), revision=rev, recursive=True) if hasattr(f, "blob_id")}
        # pull requests are never merged and only submissions/ is fetched, so other files do not matter
        added = {p: v[1] for p, v in tree(sha).items() if p.startswith("submissions/")}
        if not added:
            raise HubError("no files under submissions/")
        if len(added) > 2000 or sum(added.values()) > 500 * 1024 * 1024:  # known before anything is downloaded
            raise HubError("more than 2,000 files or 500 MB")
        # the exact commit, never "the newest": nothing pushed later can slip in
        snapshot_download(repo_id=self._id(repo), repo_type=_kind(repo), revision=sha, local_dir=str(dest), allow_patterns=["submissions/*"])
        shutil.rmtree(Path(dest) / ".cache", ignore_errors=True)  # the library's own notes

    def head(self, repo) -> str:
        return self._api().repo_info(self._id(repo), repo_type=_kind(repo), revision="main").sha

    def commit(self, repo, files, message, delete=(), parent=None) -> None:
        from huggingface_hub import CommitOperationAdd, CommitOperationDelete  # lazy
        from huggingface_hub.errors import HfHubHTTPError
        ops = [CommitOperationAdd(path_in_repo=safe_rel(p), path_or_fileobj=str(l))
               for p, l in files.items()]
        ops += [CommitOperationDelete(path_in_repo=safe_rel(p)) for p in delete]
        try:
            self._api().create_commit(repo_id=self._id(repo), repo_type=_kind(repo), operations=ops,
                                      commit_message=message, parent_commit=parent)
        except HfHubHTTPError as e:
            code = getattr(e.response, "status_code", 0)
            if parent and 400 <= code < 500 and (code in (409, 412) or self.head(repo) != parent):
                raise Moved(f"{repo} changed since it was read") from e
            raise

    def read(self, repo, path, revision=None):
        from huggingface_hub import hf_hub_download  # lazy
        _limit_waiting()
        from huggingface_hub.errors import RemoteEntryNotFoundError
        # asking for the revision first fails when the hub is away; by its own the library would hand out an old cached copy
        revision = revision or self.head(repo)
        try:
            return Path(hf_hub_download(self._id(repo), safe_rel(path), repo_type=_kind(repo), revision=revision)).read_bytes()
        except RemoteEntryNotFoundError:  # only the hub's own "no such file"; LocalEntryNotFoundError means it was not reached
            return None

    def comments(self, repo, num) -> list[str]:
        """Our own comments on a pull request."""
        me = self.whoami()
        d = self._api().get_discussion_details(repo_id=self._id(repo), repo_type=_kind(repo), discussion_num=num)
        return [e.content for e in d.events if e.type == "comment" and e.author == me]

    def comment(self, repo, num, text) -> None:
        self._api().comment_discussion(repo_id=self._id(repo), repo_type=_kind(repo),
                                       discussion_num=num, comment=str(text))

    def close_pr(self, repo, num, reason) -> None:
        self.comment(repo, num, f"Closed: {reason}")
        self._api().change_discussion_status(repo_id=self._id(repo), repo_type=_kind(repo),
                                             discussion_num=num, new_status="closed")


def _kind(repo: str) -> str:
    return "space" if repo == "board" else "dataset"


def _ops(src_dir):
    from huggingface_hub import CommitOperationAdd  # lazy
    return [CommitOperationAdd(path_in_repo=rel, path_or_fileobj=str(Path(src_dir) / rel))
            for rel in tree_entries(Path(src_dir))]


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def make_hub(spec: str):
    """`local:<path>` -> LocalHub, `hf:<owner>` -> HFHub."""
    kind, _, arg = spec.partition(":")
    if kind == "local" and arg:
        return LocalHub(arg)
    if kind == "hf" and arg:
        return HFHub(arg)
    raise HubError(f"bad hub spec {spec!r}; use local:<path> or hf:<owner>")
