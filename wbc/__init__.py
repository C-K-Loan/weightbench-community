"""wbc: pack, check and submit WeightBench run folders (contract v0.4, package A).

Constants live here so that the pipeline (package B) and the board read the same values.
"""

TOOL_NAME = "wbc"
TOOL_VERSION = "0.1.0"
BENCHMARK = "weightbench-arxiv-2611.18553"
PAPER_COMMIT = "8b6c71790a189a5f3482e10f3c270d0d74dd2723"
PAPER_HARNESS = {"name": "claude-code", "version": "2.1.358", "adapter": "claude"}
FIXED_TURNS = 200
FIXED_REPEATS = 3
TEST_SEED = 0
# Tasks whose start network is not the paper's (contract section 2, exact_network).
INEXACT_NETWORK_TASKS = ("TR01-ESC-001", "TR01-ESC-002", "TR01-ESC-003")
FAKE_PREFIX = "FAKE-"
DEFAULT_HUB = "hf:CKL"  # where contributions go
ALLOWED_SUFFIXES = (".json", ".jsonl", ".md", ".npz")
# Size limits (contract section 1). Decimal megabytes.
MAX_FILE_BYTES = 25_000_000
MAX_RUN_BYTES = 50_000_000
MAX_SUBMISSION_FILES = 2000
MAX_SUBMISSION_BYTES = 500_000_000
MAX_NPZ_UNPACKED = 200_000_000
FLOOR_AGENTS = ("baseline", "reference")
