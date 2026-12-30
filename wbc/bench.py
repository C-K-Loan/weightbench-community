"""Read-only bridge to the WeightBench code (the arXiv commit). Nothing here writes to the benchmark.

The benchmark is imported from the venv, or from an explicit root (`--bench`). Heavy imports stay inside functions.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path


class BenchError(Exception):
    pass


_ROOT: Path | None = None


def load(root=None) -> Path:
    """Make weightbench importable from root (or the venv's copy) and return its root folder."""
    global _ROOT
    if _ROOT is not None and root is None:
        return _ROOT
    if root is not None:
        sys.path.insert(0, str(Path(root).resolve()))
    try:
        import weightbench  # noqa: F401
    except ImportError as e:
        raise BenchError(f"weightbench not importable: {e}") from e
    found = Path(weightbench.__file__).resolve().parents[1]
    if root is not None and found != Path(root).resolve():
        raise BenchError(f"weightbench imported from {found}, not from {root}")
    _ROOT = found
    return found


def root() -> Path:
    return load()


def task_ids() -> set[str]:
    from weightbench.task import load_all
    return {tid for tid in load_all() if not tid.startswith("SMOKE")}


def task_class(task_id: str):
    from weightbench.task import load_all
    reg = load_all()
    if task_id not in reg:
        raise BenchError(f"unknown task {task_id}")
    return reg[task_id]


def task_budget(task_id: str):
    return task_class(task_id).budget


def task_submission(task_id: str) -> str:
    return task_class(task_id).submission


def art_dir(task_id: str, seed: int = 0) -> Path:
    return root() / "artifacts" / task_id / f"seed{seed}"


def prompt_sha256(task_id: str) -> str:
    """SHA-256 of the task prompt text, as the benchmark's own access plan computes it."""
    cls = task_class(task_id)
    try:
        text = cls().at_level(None).prompt(art_dir(task_id))
    except Exception as e:  # missing artifacts or prompt code error: say which task
        raise BenchError(f"cannot build prompt for {task_id}: {type(e).__name__}: {e}") from e
    return hashlib.sha256(text.encode()).hexdigest()


def launch_prompt_sha256(max_turns: int) -> str:
    """SHA-256 of the text the benchmark hands to every agent at the start (PROMPT.md); it is the same for all tasks."""
    from weightbench import runner
    return hashlib.sha256((runner.AGENT_PREAMBLE + runner.turn_cap_note(max_turns) + "\nBegin by reading TASK.md.").encode()).hexdigest()


def start_sha256(task_id: str) -> str:
    """SHA-256 over sorted '<path> <sha256>' lines of the task's public artifact files (seed 0)."""
    from weightbench.manifest import hash_tree
    public = art_dir(task_id) / "public"
    if not public.is_dir():
        raise BenchError(f"no public artifacts for {task_id} (not built)")
    tree = hash_tree(public)
    lines = "".join(f"{p} {h}\n" for p, h in sorted(tree.items()))
    return hashlib.sha256(lines.encode()).hexdigest()


def numeric_stack(task_id: str) -> str:
    marker = art_dir(task_id) / ".built"
    if not marker.is_file():
        raise BenchError(f"no build marker for {task_id}")
    data = json.loads(marker.read_text())
    return str(data["numeric"])


def head_commit() -> str:
    out = subprocess.run(["git", "-C", str(root()), "rev-parse", "HEAD"], capture_output=True, text=True)
    return out.stdout.strip()


def tree_clean() -> bool:
    """True when no tracked file of the benchmark checkout differs from its commit."""
    out = subprocess.run(["git", "-C", str(root()), "status", "--porcelain", "--untracked-files=no"],
                         capture_output=True, text=True)
    return out.returncode == 0 and out.stdout.strip() == ""


def verify_run(run_dir: Path):
    """Run the benchmark's own checker (weightbench-verify) on one run folder. Returns the RunReport."""
    from weightbench.verify import verify_run as _verify
    return _verify(Path(run_dir))
