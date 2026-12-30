# WeightBench Community Runs (unofficial)
Send runs of the WeightBench benchmark (arXiv 2611.18553), get them checked, see them on a board.
Tests run against a stand-in hub made of local folders.

| Part | What it does |
|---|---|
| `skill/SKILL.md` | walks an agent through run, pack, check, "send PR" |
| `wbc/` | `python -m wbc pack`, `check`, `submit` |
| `pipeline/` | watch, fetch, GitHub check (sandbox, no network, no token), gray entry, approve |
| `board/` | the static leaderboard |
| `agents/` | **the reference harness** `loop_agent.py`, its configs and prompt, a relay that keeps API keys out of the sandbox, a fake agent for tests |
| `HARNESSES.md` | how to use the reference harness, Claude Code, Codex or your own |
| `fakes/` | makes fake runs and 11 broken submissions, `e2e.sh` runs the whole flow |
| `CONTRACT.md` | file formats and rules. `SPEC.md`: how the parts fit |

Test: `WBC_TEST_BENCH=<benchmark checkout> WBC_TEST_TMP=<scratch folder> python -m pytest tests`, then `fakes/e2e.sh <new folder>` (about 3 minutes). Without the two settings, tests that need the benchmark are skipped.

## How it runs online

1. A contributor opens a pull request on the Hugging Face dataset `weightbench-inbox` (`python -m wbc submit`, or "send PR" to an agent with the skill).
2. The maintainer's machine sees it (`pipeline.watch`), fetches exactly that commit, and hands the files to GitHub (`pipeline.gh_run`).
3. GitHub checks and scores it again in a sandbox. That job has no secret and cannot publish.
4. The maintainer's machine takes the report and adds the gray "pending approval" entry to the board.
5. A maintainer accepts: `python -m pipeline.approve --hub hf:<owner> --pr N --by <name>`. The runs go into `weightbench-runs`, one table row each, and the entry becomes normal.

The Hugging Face token exists only on the maintainer's machine, at run time.

Setting it up: `python golive.py --owner <hf user> --networks <folder>` only checks and prints the plan. With the owner's yes, the same line with `--yes` creates everything as private.
