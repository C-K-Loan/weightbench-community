# Known limits and bugs

This list is by us, the makers of the community runs. We are not the authors of WeightBench, and they do not endorse this repo. The benchmark is their work.

We looked only at WeightBench commit [`8b6c717`](https://github.com/Aayush-Marasini/WeightBench/tree/8b6c71790a189a5f3482e10f3c270d0d74dd2723). A newer version may be different. The list is not complete.

Something wrong or missing here? [Open an issue](https://github.com/C-K-Loan/weightbench-community/issues/new/choose).

## A. The benchmark, as we saw it

### Three tasks do not build from today's source texts
- **Tasks:** `TR01-ESC-001`, `002`, `003`.
- **What happens:** the build downloads books from Project Gutenberg and checks a fingerprint of each file. Three files changed (books 1342, 47804, 45434), so the build stops. We saw this on 29 December 2026 and checked the three files again on 31 December 2026.
- **File:** `weightbench/tracks/tr01_circuits_lib/data.py` (`GUTENBERG_SHA256`).
- **See it:** `weightbench build --task TR01-ESC-001 --seed 0` on a machine that does not have the old files. The error names the first changed book.
- **Note:** the check of the files works as designed. If you have the old files, the authors' `docs/getting-started.md` says where to put them.
- **Effect here:** we accept today's texts. So these networks are not the paper's networks. They are marked, and they are not among the 18 main tasks.

### `TR02-SUPER-001`: a fixed rule without AI already scores 1.0
- **What happens:** at the default level the network has 1 feature and 1 hidden unit. The benchmark's own baseline (set the decoder to the transpose of the encoder) scores 1.0. Handing in no change scores 0.
- **File:** `weightbench/tracks/tr02_super.py`. The authors' text at the top of the file calls this level degenerate.
- **See it:** `weightbench build --task TR02-SUPER-001 --seed 0`, then `weightbench run --task TR02-SUPER-001 --agent baseline`.
- **Effect here:** it is one of the 18 main tasks. A score of 1.0 on it says little about the model. It can add up to 1/18 (about 0.06) to a mean.

### The flag `forward_pass_suspect` can fire when the network was not run
The rule reads the code that the agent wrote. It fires if one piece of code has two or more matrix products and something that looks like an activation. A flagged run counts 0 until a person clears it.

- **File:** `weightbench/harness/audit.py` (`transcript_flags`, `text_nonlinearity`).
- **Bounds:** a line like `np.maximum(0, W @ x)` counts as an activation, also when `x` is an upper bound and not an input. (`np.maximum(W, 0) @ x` does not count.) We saw this with a small test of the rule.
- **Comments:** when the code sits inside a shell command, for example `python -c "..."`, comments can be read as code. The word `relu` in a comment is then enough.
- **See it in our runs:** `TR01-BKD-001__claude-haiku-5-5__s0__r63` and `TR05-DEAD-002__cmd-mistral-small-2603__s0__r63`. In both, the rule does not fire when the comment lines are removed. The benchmark's runtime tracker counted no forward chain in either run. We are not an outside reviewer, and no person has cleared these two runs.
- **Effect here:** the Haiku run had 0.73 before the flag and counts 0. The Magistral run had 0 anyway.

The flag can also be right. This section only says that a flag alone does not prove that the network was run.

### One flag from the order of imports (observation, one run)
- **What happened:** a script of the agent loaded a weight file before the tracker had finished attaching to numpy. An allowed load was then flagged as `raw_weight_read`.
- **Run:** `TR02-CTRL-002__claude-haiku-5-5__s0__r62`.
- **File:** `weightbench/harness/agent_guard.py`.
- **Effect here:** on the [Agents vs Weights](https://huggingface.co/spaces/CKL/weightbench-board) page, a member of our team cleared this run. This is not an outside review. The page shows the mean with and without it.

### Other limits, written down by the authors
- "No forward pass" is enforced by detection, not made impossible. See `docs/SPEC.md`, "Limits of the sandbox", and `weightbench/harness/redteam.md`, "Known limitations". Please report a way around the checks privately to the authors, as their `SECURITY.md` asks. Do not post it here.
- The public release is not the build of the paper's study. For example, the prompt now states the turn limit. So new runs are a new measurement. See `docs/reproducing-the-paper.md`.
- The same seed with other versions of numpy or torch can give other weights. See `docs/getting-started.md`.

## B. Our own pipeline and numbers

- **What the check proves.** We take the handed-in answer (new weights or a written answer) and score it again with our copy of the original networks. This shows that this answer gets this score.
- **What it does not prove.** It does not show which model or agent made the answer. It does not show that the log is complete or unchanged. The logs and the flags come from files made on the contributor's computer. We run the benchmark's audit again on the transcript, the ledger and the network log, so a flag that was only deleted from the result is found again, but a contributor can still change the logs themselves, and some flags need files of the runtime tracker that are not sent in.
- **Damaged code in six public logs.** Until 31 December 2026 our privacy filter took code like `W2@np.maximum` for an email address and replaced it. This hit 15 places in 6 runs of Claude Haiku 5.5. No score changed. The filter is fixed, the old logs stay as they are.
- **Missing runs.** We ask for every run that was started, also the zeros. We cannot prove that all of them were sent in.
- **Flags.** There is no way to review a flag on the community board yet. A flagged run stays at 0. The score before the flag is in the dataset.
- **Few repeats.** A rank needs 3 runs per task. The ranges are still wide, and one task says very little. For example, on our Method page a gap of about 0.10 between two Haiku means over 18 tasks can be luck.
- **Two submissions of the same system** are put together on the board. The result is approximate, and it has no interval.
- **Agent against team.** We have few runs. No clear gain from a team so far.
- **Review.** A security review and a method review were done by an AI model. No outside person has reviewed this pipeline.
