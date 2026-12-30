# Build spec (internal). CONTRACT.md is the law for file formats; this file fixes the interfaces between the parts.
Python 3.12, stdlib + numpy + jsonschema only, no pickle, no eval/exec, no shell=True. Small, plain code. No network in tests. No Hugging Face or GitHub repo is created or contacted: everything runs against the LocalHub.
Test data: a scratch folder outside this repo (T). Never write test data into this repo. Python: the benchmark virtual environment (has numpy, pytest, weightbench).
Fake data: every fake model id starts with `FAKE-`. Every tool rejects such ids unless `--allow-fake` is given, and `fake: true` is carried into report and board.

## wbc/ (package A)  `python -m wbc <cmd>`
- `pack RUNS_DIR --kind fixed --submitter U --slug S --out DIR [--meta meta.json] [--allow-fake]`: copies benchmark run folders into `DIR/submissions/U/<date>-S/` in contract layout; writes run.json, candidates.jsonl, submission.json. A value it cannot know is null / "unknown" / "not_settable", never guessed; meta.json supplies the human's answers (provider, terms, share_allowed, tools, config values). Private home paths, emails and tokens in transcript.jsonl are redacted (contract: redacted, transcript_sha256_original).
- `check SUBMISSION_DIR [--allow-fake] [--json]`: contract section 8 and section 7. Prints `ok|FAIL|flag  <check>  <note>`; exit 0 only without FAIL. All checks live in `wbc/checks.py` as functions `(ctx) -> list[Finding(id, status, note)]`, so the pipeline imports the same code. Finding.status in pass, fail, flag, skip.
- `submit SUBMISSION_DIR --hub HUB --repo inbox --author U`: runs check, prints a summary, opens the pull request. Refuses when check fails.
- `wbc/hub.py`: `class LocalHub(root)` and `class HFHub` with the same methods: `open_pr(repo, src_dir, title, author) -> int`, `list_prs(repo) -> [{num, author, title, sha, status, updated}]`, `download_pr(repo, num, sha, dest)`, `commit(repo, {path_in_repo: local_path}, message, delete=())`, `read(repo, path) -> bytes|None`, `comment(repo, num, text)`, `close_pr(repo, num, reason)`. HFHub uses huggingface_hub lazily and is NOT exercised in tests; it is chosen only with `--hub hf:<owner>`. `--hub local:<path>` is the LocalHub (plain folders, sha = sha256 over sorted path+file hashes, path traversal refused). Repos: inbox, runs, results, board.

## pipeline/ (package B)
- `watch.py --hub H --state FILE [--once]`: finds new or changed open pull requests, calls the start command once per (num, sha). Limit 3 open PRs per author.
- `fetch.py --hub H --pr N --sha S --out DIR`: bytes only, at most 2,000 files / 500 MB, never parses contents except submission.json's run list to see if all runs are there (exit 3 = incomplete).
- `verify.py --in DIR --out report.json --bench REPO --artifacts DIR [--allow-fake]`: no token, no network. wbc.checks + weightbench-verify + score again from submission/ with the benchmark's own grader and OUR artifacts. Always writes a report, also on a crash (verdict reject, check id `verifier_crash`).
- `sandbox.sh`: runs verify.py with bwrap: no network, empty env, read-only inputs, only the out folder writable, limits on time, memory and processes.
- `prepublish.py --hub H --report report.json`: validates report against schemas/report.schema.json; verdict pass -> adds or replaces one entry with status `pending` in results:board.json and copies it to board:data/board.json. verdict reject -> comment only. Never opens a submitted file.
- `approve.py --hub H --pr N --by NAME [--reject REASON]`: approve: re-downloads the commit of the report, compares every hash with the report, copies run folders to runs:, entry -> `approved` with trace_path; the author cannot approve themselves unless `--own-runs` is given (recorded). reject: entry removed, line in changes, PR closed.
- `.github/workflows/`: verify.yml (jobs fetch, verify, prepublish; verify has `permissions: {}`), approve.yml (workflow_dispatch), tests.yml. Actions pinned by full commit SHA is required before real use: put `# PIN` where the SHA is not known, never invent one.
### report.json (schemas/report.schema.json, additionalProperties false everywhere, string lengths and patterns limited)
{schema:"wbc-report/0.1", verifier_version, benchmark_commit, pr, sha, author, submission_id, kind, fake, verdict: pass|reject|incomplete, level: L0..L3, system:{model, harness, harness_version, reasoning_effort}, checks:[{id,status,note}], runs:[{run_id, task, sample, score_ours, score_claimed, counted, valid, quarantined, flags:[...], level, output_tokens, wall_s, infra, files:{path:sha256}}], summary:{n_runs, n_tasks, repeats_min, mean, lo, hi, flagged, infra}}
counted = 0 if quarantined or invalid, else score_ours; infra runs are not counted. mean = mean over tasks of the per-task mean.
### board.json
{schema:"wbc-board/0.1", updated, test_data: bool, entries:[{id:"<author>/<submission_id>", status:"pending"|"approved", pr, author, kind, level, fake, system, mean, lo, hi, n_runs, n_tasks, repeats, flagged, infra, per_task:{task: mean}, submitted_at, approved_at, approved_by, trace_path}], changes:[{date, text}]}

## board/ (package C)
Static: community.html (index.html leads to agents-vs-weights/), app.js, style.css, fonts/, data/board.json. Strict CSP, no inline script or style, no CDN, textContent only. Reloads data/board.json every 60 s and updates without a page reload.

## File ownership
A: wbc/, schemas/run*, schemas/submission*, schemas/candidates*, tests/test_wbc*, skill/. B: pipeline/, .github/, schemas/report*, schemas/board*, tests/test_pipeline*. C: board/, tests/test_board*. Lead: fakes/, agents/, SPEC.md, CONTRACT.md, README.
