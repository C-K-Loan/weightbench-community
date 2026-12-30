"""python -m wbc pack|check|submit|meta-template  (see SKILL.md, step 7 and 8)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import DEFAULT_HUB, TOOL_NAME, TOOL_VERSION


def _cmd_pack(a) -> int:
    from .pack import PackError, pack
    try:
        s = pack(a.runs_dir, kind=a.kind, submitter=a.submitter, slug=a.slug, out=a.out, meta_path=a.meta,
                 allow_fake=a.allow_fake, bench_root=a.bench, only=a.only, date=a.date)
    except PackError as e:
        print(f"pack refused: {e}", file=sys.stderr)
        return 2
    print(f"packed {s['runs']} run(s) as {s['kind']} into {s['root']}")
    for d in s["dropped"]:
        print(f"dropped (not in contract layout): {d}")
    if s["redacted"]:
        print("redacted transcript.jsonl of: " + ", ".join(s["redacted"]))
    print("next: python -m wbc check " + s["root"])
    return 0


def _cmd_check(a) -> int:
    from .checks import FAIL, format_finding, run_checks
    findings = run_checks(a.submission, allow_fake=a.allow_fake, bench_root=a.bench)
    if a.json:
        print(json.dumps([{"id": f.id, "status": f.status, "note": f.note} for f in findings], indent=1))
    else:
        for f in findings:
            print(format_finding(f))
        counts = {s: sum(1 for f in findings if f.status == s) for s in ("pass", "flag", "skip", "fail")}
        print(f"{counts['pass']} ok, {counts['flag']} flag, {counts['skip']} skip, {counts['fail']} FAIL")
    return 1 if any(f.status == FAIL for f in findings) else 0


def _cmd_submit(a) -> int:
    from .submit import SubmitError, submit
    try:
        r = submit(a.submission, hub_spec=a.hub, repo=a.repo, author=a.author, allow_fake=a.allow_fake,
                   bench_root=a.bench)
    except SubmitError as e:
        print(f"submit refused: {e}", file=sys.stderr)
        return 1
    print(f"opened pull request #{r['pr']}: {r['title']}")
    return 0


def _cmd_dummy(a) -> int:
    from . import dummy
    if a.out:
        print(f"wrote {dummy.make(a.author or 'your-name', a.out)}")
    if a.send:
        r = dummy.send(a.hub, a.author)
        print(f"opened pull request #{r['pr']}: {r['url']}\nThe bot answers there in about 3 minutes. Nothing else to do.")
    if not (a.out or a.send):
        print("nothing done: use --send to try the whole way, or --out DIR to look at the files first")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m wbc", description=f"{TOOL_NAME} {TOOL_VERSION}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pack", help="copy run folders into contract layout")
    p.add_argument("runs_dir")
    p.add_argument("--kind", required=True, choices=["fixed", "experiment", "test"])
    p.add_argument("--submitter", required=True)
    p.add_argument("--slug", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--meta")
    p.add_argument("--allow-fake", action="store_true")
    p.add_argument("--bench", help="benchmark checkout (default: the imported weightbench)")
    p.add_argument("--only", help="regex on run folder names")
    p.add_argument("--date", help="YYYYMMDD for the submission id (default: today, UTC)")
    p.set_defaults(fn=_cmd_pack)
    c = sub.add_parser("check", help="run every check on a submission folder")
    c.add_argument("submission")
    c.add_argument("--allow-fake", action="store_true")
    c.add_argument("--json", action="store_true")
    c.add_argument("--bench")
    c.set_defaults(fn=_cmd_check)
    s = sub.add_parser("submit", help="check, then open a pull request on the intake hub")
    s.add_argument("submission")
    s.add_argument("--hub", default=DEFAULT_HUB, help="local:<path> or hf:<owner>")
    s.add_argument("--repo", default="inbox")
    s.add_argument("--author", required=True)
    s.add_argument("--allow-fake", action="store_true")
    s.add_argument("--bench")
    s.set_defaults(fn=_cmd_submit)
    d = sub.add_parser("dummy", help="try the whole way first: a ready-made dry run, no model, no compute")
    d.add_argument("--send", action="store_true", help="open the pull request with it")
    d.add_argument("--out", help="only write the files here")
    d.add_argument("--hub", default=DEFAULT_HUB)
    d.add_argument("--author", help="your Hugging Face user name (default: the one you are logged in with)")
    d.set_defaults(fn=_cmd_dummy)
    f = sub.add_parser("fingerprint", help="print the registry entry of the harness in this checkout")
    f.set_defaults(fn=lambda a: (print(json.dumps(__import__("wbc.fingerprint", fromlist=["x"]).all_entries(), indent=2)) or 0))
    m = sub.add_parser("meta-template", help="print the meta.json template for pack")
    m.add_argument("--config", help="a config of the reference harness (agents/configs/...json) or the team harness (agents/team/configs/...json): fills in harness and settings")
    m.set_defaults(fn=lambda a: (print(json.dumps(__import__('wbc.pack', fromlist=['x']).meta_template(a.config), indent=2)) or 0))
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
