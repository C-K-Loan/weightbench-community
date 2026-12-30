"""The start networks the verifier grades against: a file in this repo's release `networks`, checked one by one.

    python -m pipeline.networks list DIR > pipeline/networks.sha256     (maintainer, once)
    python -m pipeline.networks check DIR                               (verify job)
The list of fingerprints lives in this repo, so a changed or extra file in the release or in the cache stops the job.
"""
import argparse
import hashlib
import sys
from pathlib import Path

LIST = Path(__file__).with_name("networks.sha256")
SKIP = (".log", ".lock", ".pyc")


def files(root: Path) -> dict[str, str]:
    out = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if rel.parts[0] == ".cache":  # the download library's own notes
            continue
        if p.is_symlink():
            raise SystemExit(f"link not allowed: {rel}")
        if p.is_file() and p.suffix not in SKIP:
            out[rel.as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def check(root: Path, listing: Path = LIST) -> list[str]:
    want = dict(reversed(line.split("  ", 1)) for line in listing.read_text().splitlines() if line)
    have = files(root)
    return ([f"missing: {n}" for n in want if n not in have] + [f"not in the list: {n}" for n in have if n not in want]
            + [f"changed: {n}" for n in want if n in have and have[n] != want[n]])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(); sp = ap.add_subparsers(dest="cmd", required=True)
    for name in ("list", "check"):
        sp.add_parser(name).add_argument("dir", type=Path)
    a = ap.parse_args(argv)
    if a.cmd == "list":
        print("\n".join(f"{h}  {n}" for n, h in files(a.dir).items())); return 0
    bad = check(a.dir)
    print("\n".join(bad[:20]) or "all start networks match the list", file=sys.stderr if bad else sys.stdout)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
