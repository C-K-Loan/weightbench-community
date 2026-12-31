"""Run the benchmark's own audit again on the logs of one submitted run, to find flags that the submitted files do not have.

The functions are the benchmark's, from the pinned checkout (weightbench.harness.audit). They read transcript.jsonl,
egress.jsonl and ledger.jsonl as data. Nothing in these files is executed. The result is only ever added to the
submitted flags. It cannot see what is not in the logs: the trace files of the runtime tracker and the CPU report of
the sandbox are not submitted, and the contributor's log itself may be changed or shortened.
"""
from __future__ import annotations

import contextlib
import json
import os
import signal
from pathlib import Path

MAX_BYTES = {"transcript.jsonl": 10_000_000, "ledger.jsonl": 10_000_000, "egress.jsonl": 2_000_000}
RUN_SECONDS = 10       # the benchmark's patterns can take very long on text made for that
TOTAL_SECONDS = 120    # for all runs of one submission
NOWHERE = Path(os.devnull) / "not-there"
# compares the ledger with the tracker's trace files, which are not submitted: without them every run looks tampered
NEEDS_TRACE_FILES = {"trace_tampered"}


class _TimeUp(BaseException):
    """Not an Exception, so that no handler inside the audit swallows it."""


def _time_up(signum, frame):
    raise _TimeUp


@contextlib.contextmanager
def _limit(seconds: float):
    before = signal.signal(signal.SIGALRM, _time_up)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)


def _formats(transcript: Path) -> list[str]:
    """The benchmark's transcript formats that this log has events of. Every one found is audited, so that one added
    line cannot turn the audit of the others off."""
    found = set()
    with transcript.open("rb") as f:
        for line in f:
            try:
                ev = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(ev, dict):
                continue
            kind = str(ev.get("type", ""))
            if kind in ("system", "assistant", "user", "result"):
                found.add("claude-stream-json")
            elif "item" in ev or kind.startswith(("thread.", "turn.")):
                found.add("codex-json")
    return sorted(found)


def _audit(bench, run_dir: Path, task_id: str, level: int | None, result: dict, found: set, unseen: list) -> None:
    from weightbench.harness import audit
    task = bench.REGISTRY[task_id]().at_level(level)

    def readable(name: str) -> Path:
        path = run_dir / name
        if not path.exists() and not path.is_symlink():
            return NOWHERE
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES[name]:
            unseen.append(f"{name} too large or not a file")
            return NOWHERE
        return path

    traces, trace_limit, ledger_read = [], False, False
    ledger = readable("ledger.jsonl")
    if ledger != NOWHERE:
        try:
            led = bench.Ledger(ledger)
            traces = [e["payload"] for e in led.entries("runtime_trace")]
            trace_limit = any(led.entries("runtime_trace_limit"))
            ledger_read = True
        except Exception:
            unseen.append("ledger.jsonl unreadable")
    egress = readable("egress.jsonl")
    allowed = set(task.audit_allowed_flags) if result.get("condition", "full") == "full" else set()

    def add(transcript: Path, fmt: str) -> None:
        report = audit.audit_run(transcript, NOWHERE, egress, None, server_traces=traces, transcript_format=fmt,
                                 python_agent=result.get("agent") not in ("claude", "codex"),
                                 trace_event_limit_reached=trace_limit, cpu_cap=task.budget.cpu_seconds)
        flags = set(report["flags"]) & audit.QUARANTINE_FLAGS - allowed - NEEDS_TRACE_FILES - {"no_transcript"}
        if not ledger_read:
            flags.discard("no_runtime_trace")   # without the ledger we know of no trace at all
        found.update(flags)

    add(NOWHERE, "claude-stream-json")          # ledger and egress first: kept if the transcript takes too long
    transcript = readable("transcript.jsonl")
    if transcript != NOWHERE:
        formats = _formats(transcript)
        if not formats:
            unseen.append("unknown transcript format")
        for fmt in formats:
            add(transcript, fmt)
    elif not unseen:
        unseen.append("no transcript")


def audit_again(bench, run_dir: Path, task_id: str, level: int | None, result: dict,
                seconds: float) -> tuple[list[str], str]:
    """(flags that would quarantine the run, found in its logs; what could not be looked at, "" for nothing)."""
    found: set[str] = set()
    unseen: list[str] = []
    if seconds <= 0:
        return [], "time limit"
    try:
        with _limit(min(seconds, RUN_SECONDS)):
            _audit(bench, run_dir, task_id, level, result, found, unseen)
    except _TimeUp:
        unseen.append("time limit")
    except Exception as e:                      # any failure is a note, never a flag and never a crash
        unseen.append(type(e).__name__)
    return sorted(found), ", ".join(unseen)
