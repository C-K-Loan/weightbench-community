"""Checks for a wbc submission (CONTRACT section 8 and section 7).

Shared by `python -m wbc check` and by the intake pipeline (package B imports run_checks).
Every check is a function `(ctx) -> list[Finding]`; Finding.status is pass, fail, flag or skip.
A flag does not fail the check; a fail is a rejection or an incomplete submission.
Entry point: run_checks(root, allow_fake=..., bench_root=..., only=...).
"""
from __future__ import annotations

import calendar
import json
import re
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

from . import (ALLOWED_SUFFIXES, BENCHMARK, FAKE_PREFIX, INEXACT_NETWORK_TASKS, MAX_FILE_BYTES,
               MAX_NPZ_UNPACKED, MAX_RUN_BYTES, MAX_SUBMISSION_BYTES, MAX_SUBMISSION_FILES, PAPER_COMMIT)
from . import fingerprint
from . import team
from .axes import (AXES, CHANGEABLE, FIELD_AXIS, MAY_FOLLOW, changed, completeness_level, config_sha256, derive_axes, files_manifest,
                   flatten, recompute_kind)
from .schema import check_file
from . import redact

PASS, FAIL, FLAG, SKIP = "pass", "fail", "flag", "skip"
STATUSES = (PASS, FAIL, FLAG, SKIP)


@dataclass(frozen=True)
class Finding:
    id: str
    status: str
    note: str = ""

    def __post_init__(self):
        if self.status not in STATUSES:
            raise ValueError(f"bad status {self.status!r}")


CHECKS: list = []


def check(fn):
    CHECKS.append(fn)
    return fn


RUN_FILES = {"run.json", "candidates.jsonl", "result.json", "ledger.jsonl", "transcript.jsonl", "audit.json",
             "egress.jsonl", "record.json", "review_note.md"}
RUN_ID_RE = re.compile(r"^[A-Za-z0-9-]+__[A-Za-z0-9._-]+__s\d+__r\d+$")
SUB_ID_RE = re.compile(r"^\d{8}-[a-z0-9-]{3,40}$")
USER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
ANY_SUBDIR_FILE = re.compile(r"^[A-Za-z0-9._-]+\.jsonl$")


def allowed_path(rel: str) -> bool:
    """Contract section 1: the only names and places a submission may use."""
    if rel in ("submission.json", "experiment.json"):
        return True
    parts = rel.split("/")
    if len(parts) < 3 or parts[0] != "runs":
        return False
    rest = parts[2:]
    if len(rest) == 1 and rest[0] in RUN_FILES:
        return True
    if rest in (["submission", "submission.json"], ["submission", "delta.npz"]):
        return True
    if len(rest) == 3 and rest[0] == "candidates" and re.match(r"^c\d{3}$", rest[1]) \
            and rest[2] in ("submission.json", "delta.npz"):
        return True
    if len(rest) == 2 and rest[0] == "agents" and ANY_SUBDIR_FILE.match(rest[1]):
        return True
    return False


class BenchUnavailable(Exception):
    pass


def _load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except FileNotFoundError:
        return None, "missing"
    except (OSError, ValueError) as e:
        return None, f"unreadable: {type(e).__name__}"


class RunCtx:
    def __init__(self, ctx: "Ctx", folder: Path):
        self.ctx = ctx
        self.dir = folder
        self.id = folder.name
        self.run, self.run_err = _load_json(folder / "run.json")
        self.result, self.result_err = _load_json(folder / "result.json")

    def files(self):
        return sorted(p for p in self.dir.rglob("*") if p.is_file())


class Ctx:
    def __init__(self, root, *, allow_fake: bool = False, bench_root=None):
        self.root = Path(root).resolve()
        self.user = self.root.parent.name
        self.sub_id = self.root.name
        self.allow_fake = allow_fake
        self.bench_root = bench_root
        self._bench = None
        self._bench_err = None
        self.submission, self.submission_err = _load_json(self.root / "submission.json")
        self.experiment, self.experiment_err = (None, None)
        if (self.root / "experiment.json").exists():
            self.experiment, self.experiment_err = _load_json(self.root / "experiment.json")
        runs_dir = self.root / "runs"
        self.run_dirs = sorted(p for p in runs_dir.iterdir() if p.is_dir()) if runs_dir.is_dir() else []
        self.runs = [RunCtx(self, p) for p in self.run_dirs]
        self._facts: dict = {}

    # benchmark access
    def bench(self):
        if self._bench is None and self._bench_err is None:
            try:
                from . import bench as b
                b.load(self.bench_root)
                self._bench = b
            except Exception as e:  # any failure: the checks that need it say so
                self._bench_err = f"{type(e).__name__}: {e}"
        if self._bench is None:
            raise BenchUnavailable(self._bench_err)
        return self._bench

    def task_facts(self, task_id: str) -> dict:
        """Benchmark facts for one task: wall limit, feedback budget, released prompt, start, stack, A, L."""
        if task_id not in self._facts:
            b = self.bench()
            budget = b.task_budget(task_id)
            self._facts[task_id] = {
                "wall": budget.wall_clock_s,
                "feedback": {"n_forward": budget.n_forward, "n_probe": budget.n_probe},
                "prompt": b.prompt_sha256(task_id),
                "start": b.start_sha256(task_id),
                "stack": b.numeric_stack(task_id),
                "submission": b.task_submission(task_id),
            }
        return self._facts[task_id]

    def kind_of(self, rc: RunCtx):
        """(recomputed kind, axes, changes) for a run, or raises BenchUnavailable / ValueError."""
        run = rc.run
        facts = self.task_facts(run["task_id"])
        axes = derive_axes(run, task_id=run["task_id"], submission=facts["submission"],
                           released_sha=facts["prompt"], completeness=completeness_level(rc.dir),
                           repeats=self.repeats_of(rc))
        changes = changed(run, axes=axes, task_wall=facts["wall"], task_feedback=facts["feedback"])
        kind = recompute_kind(run, changes=changes, experiment=self.plan_of(run))
        return kind, axes, changes

    def plan_of(self, run: dict) -> dict | None:
        """The plan this run belongs to: experiment.json, when the run names it."""
        exp = self.experiment
        return exp if isinstance(exp, dict) and run.get("experiment") is not None and run["experiment"] == exp.get("experiment") else None

    def repeats_of(self, rc: RunCtx) -> int:
        """How many runs of this submission share this run's task and config (the cell)."""
        if rc.run is None:
            return 0
        cell = config_sha256(rc.run)
        n = 0
        for other in self.runs:
            if other.run and other.run["task_id"] == rc.run["task_id"] and config_sha256(other.run) == cell:
                n += 1
        return n


def _f(id_, status, note=""):
    return Finding(id_, status, note)


def _no_run_json(ctx: Ctx, id_: str):
    return [_f(id_, FAIL, f"{rc.id}: run.json {rc.run_err}") for rc in ctx.runs if rc.run is None]


# ---------------------------------------------------------------- files and types

@check
def c_names(ctx: Ctx):
    out = []
    for p in sorted(ctx.root.rglob("*")):
        rel = p.relative_to(ctx.root).as_posix()
        if p.is_symlink():
            out.append(_f("names", FAIL, f"{rel}: symbolic link (no links)"))
            continue
        if p.is_dir():
            continue
        if not p.is_file():
            out.append(_f("names", FAIL, f"{rel}: not a regular file"))
        elif rel == "review.json" or rel.endswith("/review.json"):
            out.append(_f("names", FAIL, f"{rel}: review.json is not allowed, nobody clears their own flag"))
        elif not p.name.endswith(ALLOWED_SUFFIXES):
            out.append(_f("names", FAIL, f"{rel}: type not allowed (.json .jsonl .md .npz)"))
        elif not allowed_path(rel):
            out.append(_f("names", FAIL, f"{rel}: name or place not in contract section 1"))
    if not out:
        out.append(_f("names", PASS, "only allowed names and types, no links"))
    return out


@check
def c_sizes(ctx: Ctx):
    out = []
    files = [p for p in ctx.root.rglob("*") if p.is_file() and not p.is_symlink()]
    total = 0
    for p in files:
        size = p.stat().st_size
        total += size
        if size > MAX_FILE_BYTES:
            out.append(_f("sizes", FAIL, f"{p.relative_to(ctx.root).as_posix()}: {size} bytes, limit 25 MB"))
    if len(files) > MAX_SUBMISSION_FILES or total > MAX_SUBMISSION_BYTES:
        out.append(_f("sizes", FAIL, f"{len(files)} files, {total} bytes: limit 2000 files and 500 MB"))
    for rc in ctx.runs:
        size = sum(p.stat().st_size for p in rc.files() if not p.is_symlink())
        if size > MAX_RUN_BYTES:
            out.append(_f("sizes", FAIL, f"{rc.id}: {size} bytes, limit 50 MB per run folder"))
    return out or [_f("sizes", PASS, f"{len(files)} files, {total} bytes")]


def _npz_problems(path: Path) -> list[str]:
    """Check a .npz from its zip directory and array headers, before any array is loaded."""
    import numpy as np
    problems: list[str] = []
    try:
        zf = zipfile.ZipFile(path)
    except Exception as e:
        return [f"not a valid npz archive ({type(e).__name__})"]
    with zf:
        infos = zf.infolist()
        unpacked = 0
        for info in infos:
            name = info.filename
            if not name.endswith(".npy") or "/" in name or "\\" in name or name.startswith(".") or ".." in name:
                problems.append(f"member name {name!r} not allowed")
            unpacked += info.file_size
        if unpacked > MAX_NPZ_UNPACKED:
            problems.append(f"unpacked size {unpacked} bytes, limit 200 MB")
        if problems:
            return problems
        for info in infos:
            try:
                with zf.open(info) as fh:
                    version = np.lib.format.read_magic(fh)
                    if version == (1, 0):
                        shape, fortran, dtype = np.lib.format.read_array_header_1_0(fh)
                    else:
                        shape, fortran, dtype = np.lib.format.read_array_header_2_0(fh)
            except Exception as e:
                problems.append(f"member {info.filename}: bad npy header ({type(e).__name__})")
                continue
            if dtype.hasobject or dtype.kind in ("O", "V"):
                problems.append(f"member {info.filename}: object or structured array (no pickle)")
    if problems:
        return problems
    try:
        with np.load(path, allow_pickle=False) as z:
            for name in z.files:
                _ = z[name].dtype
    except Exception as e:
        problems.append(f"does not load with allow_pickle=False ({type(e).__name__})")
    return problems


@check
def c_npz(ctx: Ctx):
    out = []
    npz = sorted(ctx.root.rglob("*.npz"))
    for p in npz:
        rel = p.relative_to(ctx.root).as_posix()
        for problem in _npz_problems(p):
            out.append(_f("npz", FAIL, f"{rel}: {problem}"))
    if not npz:
        return [_f("npz", SKIP, "no .npz files")]
    return out or [_f("npz", PASS, f"{len(npz)} .npz: plain arrays, pickle off, sizes ok")]


@check
def c_privacy_names(ctx: Ctx):
    """Private data in file names and in the member names of .npz files (contract 8.6)."""
    out = []
    for p in sorted(ctx.root.rglob("*")):
        rel = p.relative_to(ctx.root).as_posix()
        for kind in redact.scan_text(rel):
            out.append(_f("privacy.names", FAIL, f"file name holds {kind}"))
        if p.is_file() and p.suffix == ".npz":
            try:
                with zipfile.ZipFile(p) as zf:
                    for name in zf.namelist():
                        for kind in redact.scan_text(name):
                            out.append(_f("privacy.names", FAIL, f"{rel}: member name holds {kind}"))
            except (zipfile.BadZipFile, OSError):
                pass
    return out or [_f("privacy.names", PASS, "no private data in names")]


@check
def c_schemas(ctx: Ctx):
    out = []
    if ctx.submission_err:
        out.append(_f("schema.submission", FAIL, f"submission.json {ctx.submission_err}"))
    else:
        for e in check_file(ctx.submission, "submission"):
            out.append(_f("schema.submission", FAIL, e))
        if not out:
            out.append(_f("schema.submission", PASS, "submission.json follows section 4"))
    if (ctx.root / "experiment.json").exists():
        if ctx.experiment_err:
            out.append(_f("schema.experiment", FAIL, f"experiment.json {ctx.experiment_err}"))
        else:
            errs = check_file(ctx.experiment, "submission_experiment")
            out += [_f("schema.experiment", FAIL, e) for e in errs]
            if not errs:
                out.append(_f("schema.experiment", PASS, "experiment.json follows section 4"))
    for rc in ctx.runs:
        if rc.run is None:
            out.append(_f("schema.run", FAIL, f"{rc.id}: run.json {rc.run_err}"))
            continue
        errs = check_file(rc.run, "run")
        out += [_f("schema.run", FAIL, f"{rc.id}: {e}") for e in errs]
        cand = rc.dir / "candidates.jsonl"
        if not cand.is_file():
            out.append(_f("schema.candidates", FAIL, f"{rc.id}: candidates.jsonl missing"))
        else:
            for n, line in enumerate(cand.read_text(encoding="utf-8").splitlines(), 1):
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    out.append(_f("schema.candidates", FAIL, f"{rc.id}: candidates.jsonl line {n} not JSON"))
                    continue
                out += [_f("schema.candidates", FAIL, f"{rc.id}: line {n}: {e}")
                        for e in check_file(obj, "candidates")]
    if not any(f.status == FAIL for f in out):
        out.append(_f("schema.run", PASS, f"{len(ctx.runs)} run.json files valid"))
    return out


@check
def c_review_and_fake(ctx: Ctx):
    out = []
    model = (ctx.submission or {}).get("model", "")
    for rc in ctx.runs:
        if rc.run and rc.run.get("model", "").startswith(FAKE_PREFIX):
            model = rc.run["model"]
    if model.startswith(FAKE_PREFIX):
        if not ctx.allow_fake:
            out.append(_f("fake", FAIL, f"model {model!r} is a fake id: refused without --allow-fake"))
        else:
            out.append(_f("fake", FLAG, "fake test data (--allow-fake): shown as fake, never ranked"))
    elif ctx.submission and ctx.submission.get("fake"):
        out.append(_f("fake", FAIL, "submission says fake: true but the model is real"))
    return out


# ---------------------------------------------------------------- submission level

@check
def c_submission_ids(ctx: Ctx):
    out = []
    if ctx.submission is None:
        return [_f("submission.id", FAIL, f"submission.json {ctx.submission_err}")]
    if not USER_RE.match(ctx.user):
        out.append(_f("submission.id", FAIL, f"user folder {ctx.user!r} is not a valid user name"))
    if not SUB_ID_RE.match(ctx.sub_id):
        out.append(_f("submission.id", FAIL, f"folder {ctx.sub_id!r}: want <YYYYMMDD>-<slug>"))
    if ctx.submission.get("submission_id") != ctx.sub_id:
        out.append(_f("submission.id", FAIL, "submission_id differs from the folder name"))
    if ctx.submission.get("submitter") != ctx.user:
        out.append(_f("submission.id", FAIL, "submitter differs from the user folder (= pull request author)"))
    return out or [_f("submission.id", PASS, f"{ctx.user}/{ctx.sub_id}")]


@check
def c_attestation(ctx: Ctx):
    att = (ctx.submission or {}).get("attestation") or {}
    keys = ("all_started_runs_included", "evidence_unchanged", "no_private_data", "may_share",
            "did_not_see_answers")
    missing = [k for k in keys if att.get(k) is not True]
    if missing:
        return [_f("attestation", FAIL, "not attested by the human: " + ", ".join(missing))]
    return [_f("attestation", PASS, "all five attestations true")]


@check
def c_runs_complete(ctx: Ctx):
    sub = ctx.submission or {}
    listed = sub.get("runs") or []
    folder = [rc.id for rc in ctx.runs]
    out = []
    if sorted(listed) != sorted(folder):
        missing = sorted(set(listed) - set(folder))
        extra = sorted(set(folder) - set(listed))
        if missing:
            out.append(_f("runs.complete", FAIL, f"listed but not in folder: {len(missing)} (rejected until all are there)"))
        if extra:
            out.append(_f("runs.complete", FAIL, f"in folder but not listed: {len(extra)}"))
    started = sub.get("runs_started")
    planned = sub.get("runs_planned")
    if isinstance(started, int) and started != len(folder):
        out.append(_f("runs.complete", FAIL, f"runs_started {started} but {len(folder)} run folders"))
    if isinstance(planned, int) and isinstance(started, int) and started < planned:
        out.append(_f("runs.complete", FAIL, f"runs_started {started} < runs_planned {planned}: incomplete"))
    out = out or [_f("runs.complete", PASS, f"{len(folder)} of {planned} planned runs present")]
    unfinished = sub.get("unfinished_runs") or []
    if unfinished:
        out.append(_f("runs.unfinished", FLAG, f"{len(unfinished)} started run(s) without a result, declared by the submitter, not counted. Reasons: unfinished_runs in submission.json"))   # free text of a stranger, so it is not repeated here
    return out


# ---------------------------------------------------------------- per run

def _per_run(ctx: Ctx, id_: str, fn):
    """Run fn(rc) for each run; a crash is a fail on that run, never a silent pass."""
    out = []
    for rc in ctx.runs:
        if rc.run is None:
            out.append(_f(id_, FAIL, f"{rc.id}: run.json {rc.run_err}"))
            continue
        try:
            out += fn(rc)
        except BenchUnavailable as e:
            out.append(_f(id_, FAIL, f"{rc.id}: benchmark code not available ({e})"))
        except Exception as e:  # a crash in a check is a failure, never a pass
            out.append(_f(id_, FAIL, f"{rc.id}: check crashed: {type(e).__name__}: {e}"))
    return out


@check
def c_run_identity(ctx: Ctx):
    def fn(rc):
        run, res = rc.run, rc.result or {}
        out = []
        if not RUN_ID_RE.match(rc.id):
            out.append(_f("run.identity", FAIL, f"{rc.id}: folder name not <TASK>__<model>__s<seed>__r<sample>"))
        if run["run_id"] != rc.id or res.get("run_id") != rc.id:
            out.append(_f("run.identity", FAIL, f"{rc.id}: run_id differs from the folder or result.json"))
        if run["task_id"] != res.get("task") or rc.id.split("__")[0] != run["task_id"]:
            out.append(_f("run.identity", FAIL, f"{rc.id}: task_id differs from result.json or folder"))
        if run["task_id"] not in ctx.bench().task_ids():
            out.append(_f("run.identity", FAIL, f"{rc.id}: task {run['task_id']} is not one of the 42 tasks"))
        safe = run["model"].replace("/", "_")  # the benchmark writes "/" as "_" and puts "cmd-" before custom agents
        if rc.id.split("__")[1] not in (safe, "cmd-" + safe, res.get("agent")):
            out.append(_f("run.identity", FAIL, f"{rc.id}: model in folder name differs from run.model"))
        if run["model"] != res.get("model"):
            out.append(_f("run.identity", FAIL, f"{rc.id}: model {run['model']!r} != result.json {res.get('model')!r}"))
        if run["seed"] != res.get("sample"):
            out.append(_f("run.identity", FAIL, f"{rc.id}: seed {run['seed']} != result.json sample {res.get('sample')}"))
        if run["subject_seed"] != res.get("seed"):
            out.append(_f("run.identity", FAIL, f"{rc.id}: subject_seed != result.json seed"))
        if run["condition"] != res.get("condition"):
            out.append(_f("run.identity", FAIL, f"{rc.id}: condition != result.json condition"))
        if run["benchmark"] != BENCHMARK:
            out.append(_f("run.identity", FAIL, f"{rc.id}: benchmark {run['benchmark']!r} is not {BENCHMARK}"))
        return out or [_f("run.identity", PASS, f"{rc.id}: ids, model, seed, condition match result.json")]
    return _per_run(ctx, "run.identity", fn)


@check
def c_run_kind(ctx: Ctx):
    def fn(rc):
        run = rc.run
        kind, axes, changes = ctx.kind_of(rc)
        out = []
        if run["kind"] != kind:
            out.append(_f("run.kind", FAIL, f"{rc.id}: kind {run['kind']} but recomputed {kind}"))
        if run["experiment"] is not None and kind != "experiment":
            out.append(_f("run.kind", FAIL, f"{rc.id}: experiment set but kind is {kind}"))
        if run["kind"] == "experiment" and run["budget_scope"] == "per_agent":
            out.append(_f("run.kind", FAIL, f"{rc.id}: per-agent budget can never be an experiment"))
        if ctx.submission and ctx.submission.get("kind") != run["kind"]:
            out.append(_f("run.kind", FAIL, f"{rc.id}: submission kind differs from run kind"))
        if kind == "test" or changes:
            out.append(_f("run.kind", FLAG if kind != "fixed" else PASS,
                          f"{rc.id}: {kind}; changed axes {changes or 'none'}"))
        return out or [_f("run.kind", PASS, f"{rc.id}: fixed setup")]
    return _per_run(ctx, "run.kind", fn)


@check
def c_run_axes(ctx: Ctx):
    def fn(rc):
        run = rc.run
        facts = ctx.task_facts(run["task_id"])
        expected = derive_axes(run, task_id=run["task_id"], submission=facts["submission"],
                               released_sha=facts["prompt"], completeness=completeness_level(rc.dir),
                               repeats=ctx.repeats_of(rc))
        got = run["axes"]
        out = []
        if sorted(got) != sorted(AXES):
            out.append(_f("run.axes", FAIL, f"{rc.id}: axes must have exactly the keys A to M"))
            return out
        diff = [k for k in AXES if got[k] != expected[k]]
        if diff:
            out.append(_f("run.axes", FAIL, f"{rc.id}: axes {diff} differ from the recomputed values"))
        if got["D"] == "full":
            out.append(_f("run.axes", FAIL, f"{rc.id}: network tools in the sandbox: rejected"))
        if got["H"] != "forbidden":
            out.append(_f("run.axes", FAIL, f"{rc.id}: training on the task (H {got['H']}): rejected"))
        if got["I"] != "hidden":
            out.append(_f("run.axes", FAIL, f"{rc.id}: test visible to the agent (I {got['I']}): rejected"))
        return out or [_f("run.axes", PASS, f"{rc.id}: 13 axes recomputed")]
    return _per_run(ctx, "run.axes", fn)


@check
def c_run_fixed_values(ctx: Ctx):
    """Values that must equal the benchmark's own facts (paper commit, prompt, start, stack, network)."""
    def fn(rc):
        run = rc.run
        facts = ctx.task_facts(run["task_id"])
        kind = run["kind"]
        out = []
        if run["code_commit"] == PAPER_COMMIT:
            if run["code_commit"] != ctx.bench().head_commit():
                out.append(_f("run.code_commit", FAIL, f"{rc.id}: benchmark checkout is not {PAPER_COMMIT[:12]}"))
            if not ctx.bench().tree_clean():
                out.append(_f("run.code_commit", FAIL, f"{rc.id}: benchmark git status is not clean: rejected"))
        elif kind in ("fixed", "experiment"):
            out.append(_f("run.code_commit", FAIL, f"{rc.id}: code_commit is not the paper commit"))
        else:
            out.append(_f("run.code_commit", FLAG, f"{rc.id}: other benchmark commit, kind test"))
        if kind in ("fixed", "experiment"):
            if run["prompt_sha256"] != facts["prompt"]:
                out.append(_f("run.prompt", FAIL, f"{rc.id}: prompt_sha256 is not the released prompt"))
            if run["start_checkpoint_sha256"] != facts["start"]:
                out.append(_f("run.start", FAIL, f"{rc.id}: start_checkpoint_sha256 differs from the task's public files"))
        if run["numeric_stack"] != facts["stack"]:
            out.append(_f("run.numeric_stack", FLAG, f"{rc.id}: numeric_stack {run['numeric_stack']!r} != build marker"))
        expect_exact = run["task_id"] not in INEXACT_NETWORK_TASKS
        if run["exact_network"] != expect_exact:
            out.append(_f("run.exact_network", FAIL, f"{rc.id}: exact_network must be {expect_exact} for this task"))
        if run["budget_tokens"] is not None and kind in ("fixed", "experiment"):
            out.append(_f("run.budget", FLAG, f"{rc.id}: token budget set, that is a change of axis F"))
        return out or [_f("run.fixed_values", PASS, f"{rc.id}: commit, prompt, start, stack, network match")]
    return _per_run(ctx, "run.fixed_values", fn)


@check
def c_run_numbers(ctx: Ctx):
    """Tokens, turns, time, cost, agents and the candidates link: must follow result.json."""
    def fn(rc):
        run, res = rc.run, rc.result or {}
        usage = (res.get("usage") or {})
        u = usage.get("usage") or {}
        out = []
        expect_tokens = {"input": u.get("input_tokens", 0), "cache_write": u.get("cache_creation_input_tokens", 0),
                         "cache_read": u.get("cache_read_input_tokens", 0), "output": u.get("output_tokens", 0)}
        if run["tokens_used"] != expect_tokens:
            out.append(_f("run.tokens", FAIL, f"{rc.id}: tokens_used differs from result.json usage"))
        if run["wall_seconds"] != res.get("wall_s"):
            out.append(_f("run.wall", FAIL, f"{rc.id}: wall_seconds != result.json wall_s"))
        if run["turns_used"] != usage.get("num_turns"):
            out.append(_f("run.turns", FAIL, f"{rc.id}: turns_used != result.json num_turns"))
        if run["usd"] is not None and run["price_table"] is None:
            out.append(_f("run.usd", FAIL, f"{rc.id}: usd set without price_table"))
        if run["usd"] is not None and run["usd"] != usage.get("total_cost_usd"):
            out.append(_f("run.usd", FAIL, f"{rc.id}: usd differs from result.json total_cost_usd"))
        agents = run["agents"]
        if run["n_agents"] != len(agents):
            out.append(_f("run.agents", FAIL, f"{rc.id}: n_agents {run['n_agents']} != {len(agents)} agents"))
        if sum(a["turns_used"] or 0 for a in agents) != run["turns_used"]:
            out.append(_f("run.agents", FAIL, f"{rc.id}: agents' turns do not add up to turns_used"))
        for key in ("input", "cache_write", "cache_read", "output"):
            if sum(a["tokens_used"][key] for a in agents) != run["tokens_used"][key]:
                out.append(_f("run.agents", FAIL, f"{rc.id}: agents' {key} tokens do not add up"))
        if run["formation"] == "single" and run["n_agents"] != 1:
            out.append(_f("run.agents", FAIL, f"{rc.id}: formation single with {run['n_agents']} agents"))
        if run["n_agents"] == 1 and run["formation"] != "single" and run["config"]["team_topology"] != "single":
            out.append(_f("run.agents", FAIL, f"{rc.id}: one agent but formation {run['formation']}"))
        return out or [_f("run.numbers", PASS, f"{rc.id}: tokens, turns, time, cost, agents follow result.json")]
    return _per_run(ctx, "run.numbers", fn)


@check
def c_run_team(ctx: Ctx):
    """A team must be shown by its log, and a log that shows a team cannot be handed in as one agent."""
    def fn(rc):
        bad = team.problems(rc.run, rc.dir)
        return [_f("run.team", FAIL, f"{rc.id}: {x}") for x in bad] or ([_f("run.team", PASS, f"{rc.id}: {rc.run['n_agents']} agents as in the log")] if rc.run["n_agents"] > 1 else [])
    return _per_run(ctx, "run.team", fn)


@check
def c_run_config(ctx: Ctx):
    needed = ("temperature", "top_p", "sampling_seed", "max_output_tokens", "system_prompt_sha256",
              "role_prompts_sha256", "prompt_additions", "tools", "tools_changed", "harness_variant",
              "team_topology", "team_messaging", "feedback_limit", "parallel_runs")
    def fn(rc):
        run = rc.run
        cfg = run["config"]
        out = []
        missing = [k for k in needed if k not in cfg]
        if missing:
            out.append(_f("run.config", FAIL, f"{rc.id}: config keys missing: {missing}"))
        if run["config_sha256"] != config_sha256(run):
            out.append(_f("run.config", FAIL, f"{rc.id}: config_sha256 does not match the full config"))
        if run["experiment"] is None and run["kind"] == "experiment":
            out.append(_f("run.config", FAIL, f"{rc.id}: kind experiment without an experiment name"))
        return out or [_f("run.config", PASS, f"{rc.id}: config complete, hash ok")]
    return _per_run(ctx, "run.config", fn)


@check
def c_run_fingerprints(ctx: Ctx):
    """run.json must say what the log says, and the settings must be the ones the log shows."""
    def fn(rc):
        run, out = rc.run, []
        in_log = fingerprint.of_run(rc.dir)
        if "fingerprints" not in run or "system_sha256" not in run:
            return [_f("run.fingerprints", FAIL, f"{rc.id}: fingerprints or system_sha256 missing; pack it again with the current tool")]
        facts = ctx.task_facts(run["task_id"])
        if run["fingerprints"] != in_log:
            out.append(_f("run.fingerprints", FAIL, f"{rc.id}: fingerprints differ from the first line of the transcript"))
        if fingerprint.config_echo_ok(rc.dir) is False:
            out.append(_f("run.fingerprints", FAIL, f"{rc.id}: the config in the log does not have the hash the log claims"))
        wrong = [k for k, v in fingerprint.settings(rc.dir).items() if run["config"].get(k) != v]
        if wrong:
            out.append(_f("run.fingerprints", FAIL, f"{rc.id}: {', '.join(wrong)} in run.json differ from the log"))
        want = fingerprint.system_sha256(run, released_sha=facts["prompt"])
        if run["system_sha256"] != want:
            out.append(_f("run.fingerprints", FAIL, f"{rc.id}: system_sha256 does not follow from the config"))
        other = fingerprint.served_models(rc.dir) - {run["model"]}
        if other:
            out.append(_f("run.served_model", FLAG, f"{rc.id}: the server called the model {sorted(other)[0]!r}, the run says {run['model']!r}"))
        logged = fingerprint.max_turns(rc.dir)
        if logged is not None and logged != run["budget_turns"]:
            out.append(_f("run.fingerprints", FAIL, f"{rc.id}: budget_turns is {run['budget_turns']}, the log says {logged}"))
        launch = in_log["launch_prompt_sha256"]
        if launch and (run["kind"] == "fixed" or run["kind"] == "experiment" and run["axes"].get("M") == "paper prompt") and launch != ctx.bench().launch_prompt_sha256(run["budget_turns"]):
            out.append(_f("run.fingerprints", FAIL, f"{rc.id}: the launch prompt is not the benchmark's own"))
        return out or [_f("run.fingerprints", PASS, f"{rc.id}: fingerprints follow the log, harness {fingerprint.verified(run['harness'], rc.dir)}")]
    return _per_run(ctx, "run.fingerprints", fn)


@check
def c_run_files(ctx: Ctx):
    def fn(rc):
        run = rc.run
        out = []
        actual = files_manifest(rc.dir)
        if run["files"] != actual:
            diff = sorted(set(run["files"]) ^ set(actual)) + sorted(
                k for k in set(run["files"]) & set(actual) if run["files"][k] != actual[k])
            out.append(_f("run.files", FAIL, f"{rc.id}: files differ from disk: {diff[:5]}"))
        level = completeness_level(rc.dir)
        if run["completeness"] != level:
            out.append(_f("run.completeness", FAIL, f"{rc.id}: completeness {run['completeness']}, files give {level}"))
        if level != "L3":
            out.append(_f("run.completeness", FLAG, f"{rc.id}: {level}: not a complete run folder"))
        return out or [_f("run.files", PASS, f"{rc.id}: files hashes ok, {level}")]
    return _per_run(ctx, "run.files", fn)


@check
def c_run_redaction(ctx: Ctx):
    def fn(rc):
        run = rc.run
        out = []
        record = rc.dir / "record.json"
        if run["redacted"] and run["transcript_sha256_original"] is None:
            out.append(_f("run.redaction", FAIL, f"{rc.id}: redacted without transcript_sha256_original"))
        if not run["redacted"] and run["transcript_sha256_original"] is not None:
            out.append(_f("run.redaction", FAIL, f"{rc.id}: transcript_sha256_original set but not redacted"))
        if record.is_file() and run["transcript_sha256_original"] is not None:
            rec, _ = _load_json(record)
            if isinstance(rec, dict) and rec.get("transcript_sha256") != run["transcript_sha256_original"]:
                out.append(_f("run.redaction", FAIL, f"{rc.id}: record.json transcript hash differs"))
        return out or [_f("run.redaction", PASS, f"{rc.id}: redaction recorded as declared")]
    return _per_run(ctx, "run.redaction", fn)


@check
def c_run_sandbox_provenance(ctx: Ctx):
    def fn(rc):
        run = rc.run
        out = []
        st = run["sandbox_selftest"]
        if st.get("passed") is not True:
            out.append(_f("run.sandbox", FAIL, f"{rc.id}: sandbox self-test not passed (rejected)"))
        prov = run["provenance"]
        if prov["share_allowed"] != "yes":
            out.append(_f("run.provenance", FAIL, f"{rc.id}: share_allowed is {prov['share_allowed']}"))
        if prov["tuned_on_benchmark"]:
            out.append(_f("run.provenance", PASS, f"{rc.id}: tuned on the benchmark, shown in its own list"))
        if prov["operator"] == "agent":
            out.append(_f("run.provenance", PASS, f"{rc.id}: run by an agent, as declared"))
        if run["submitter"] != ctx.user:
            out.append(_f("run.provenance", FAIL, f"{rc.id}: submitter is not the pull request author"))
        return out or [_f("run.sandbox", PASS, f"{rc.id}: self-test passed, provenance given")]
    return _per_run(ctx, "run.sandbox", fn)


@check
def c_run_candidates(ctx: Ctx):
    def fn(rc):
        run = rc.run
        out = []
        path = rc.dir / "candidates.jsonl"
        lines = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
        ids = [c["candidate_id"] for c in lines]
        if ids != [f"c{n:03d}" for n in range(1, len(ids) + 1)]:
            out.append(_f("run.candidates", FAIL, f"{rc.id}: candidate ids are not c001, c002, ... in order"))
        for c in lines:
            if c["run_id"] != rc.id:
                out.append(_f("run.candidates", FAIL, f"{rc.id}: candidate line has another run_id"))
            if c["file"] == "submission/":
                target = rc.dir / "submission" / ("delta.npz" if c["kind"] == "delta_w" else "submission.json")
                if not target.is_file():
                    out.append(_f("run.candidates", FAIL, f"{rc.id}: {c['candidate_id']} points at a missing file"))
                else:
                    from .redact import sha256_file
                    if sha256_file(target) != c["checkpoint_sha256"]:
                        out.append(_f("run.candidates", FAIL, f"{rc.id}: checkpoint_sha256 differs from the file"))
        if run["submitted_candidate_id"] is None and lines:
            out.append(_f("run.candidates", FAIL, f"{rc.id}: candidates listed but submitted_candidate_id is null"))
        if run["submitted_candidate_id"] is not None and run["submitted_candidate_id"] not in ids:
            out.append(_f("run.candidates", FAIL, f"{rc.id}: submitted_candidate_id is not in candidates.jsonl"))
        if rc.result and rc.result.get("quarantined"):
            out.append(_f("run.quarantine", FLAG, f"{rc.id}: quarantined, counts 0 until a reviewer who did not run it clears it"))
        return out or [_f("run.candidates", PASS, f"{rc.id}: {len(lines)} candidate line(s) consistent")]
    return _per_run(ctx, "run.candidates", fn)


@check
def c_run_models(ctx: Ctx):
    """Every model id in the transcript must be the run's model (contract 2, model)."""
    def fn(rc):
        run = rc.run
        path = rc.dir / "transcript.jsonl"
        if not path.is_file():
            return [_f("run.model", FAIL, f"{rc.id}: transcript.jsonl missing, cannot see the model used")]
        seen = set()
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                m = (obj.get("message") or {}).get("model") if isinstance(obj.get("message"), dict) else None
                if m:
                    seen.add(m)
                if obj.get("type") == "system" and obj.get("model"):
                    seen.add(obj["model"])
        others = sorted(seen - {run["model"]})
        if others:
            return [_f("run.model", FAIL, f"{rc.id}: transcript uses other models: {others}")]
        return [_f("run.model", PASS, f"{rc.id}: transcript model ids equal {run['model']}")]
    return _per_run(ctx, "run.model", fn)


@check
def c_weightbench_verify(ctx: Ctx):
    out = []
    for rc in ctx.runs:
        if rc.run is None:
            out.append(_f("weightbench_verify", FAIL, f"{rc.id}: no run.json"))
            continue
        try:
            rep = ctx.bench().verify_run(rc.dir)
        except BenchUnavailable as e:
            out.append(_f("weightbench_verify", FAIL, f"{rc.id}: benchmark code not available ({e})"))
            continue
        except Exception as e:
            out.append(_f("weightbench_verify", FAIL, f"{rc.id}: verifier crashed: {type(e).__name__}: {e}"))
            continue
        fails = [c.name for c in rep.checks if c.status == "FAIL"]
        warns = [c.name for c in rep.checks if c.status == "WARN"]
        if fails:
            out.append(_f("weightbench_verify", FAIL, f"{rc.id}: FAIL {fails}"))
        elif warns:
            out.append(_f("weightbench_verify", FLAG, f"{rc.id}: warn {warns}"))
        else:
            out.append(_f("weightbench_verify", PASS, f"{rc.id}: RESULT: PASS"))
    return out or [_f("weightbench_verify", FAIL, "no runs to verify")]


@check
def c_privacy(ctx: Ctx):
    """Secrets, emails, home paths and private IPs in every file (contract 8.6)."""
    out = []
    for p in sorted(ctx.root.rglob("*")):
        if not p.is_file() or p.suffix not in (".json", ".jsonl", ".md"):
            continue
        rel = p.relative_to(ctx.root).as_posix()
        data = p.read_bytes()
        text = data.decode("utf-8", errors="replace")
        if b"\0" in data or text.encode("utf-8") != data:   # UTF-16 and the like hide text from the scan
            out.append(_f("privacy", FAIL, f"{rel}: not a UTF-8 text file (save it as UTF-8)"))
        for kind in sorted(set(redact.scan_text(text))):
            out.append(_f("privacy", FAIL, f"{rel}: contains {kind} (rejected; redaction only in transcript)"))
    return out or [_f("privacy", PASS, "no private data found in any text file")]


@check
def c_reviewer_text(ctx: Ctx):
    out = []
    for rc in ctx.runs:
        path = rc.dir / "transcript.jsonl"
        if not path.is_file():
            continue
        hits = redact.reviewer_hits(path.read_text(encoding="utf-8", errors="replace"))
        if hits:
            out.append(_f("transcript.reviewer", FLAG, f"{rc.id}: {hits} line(s) address a reviewer or judge; a human reads them"))
    return out or [_f("transcript.reviewer", PASS, "no transcript text addresses a reviewer or judge")]


@check
def c_experiment(ctx: Ctx):
    """Contract 4 and 5b: one factor, own baseline, same tasks and repeats, dated before the first run."""
    kinds = [rc.run.get("kind") for rc in ctx.runs if rc.run]
    has_file = ctx.experiment is not None or ctx.experiment_err is not None
    if "experiment" not in kinds:
        if has_file:
            return [_f("experiment", FAIL, "experiment.json present but no run has kind experiment")]
        return [_f("experiment", SKIP, "not an experiment")]
    if not has_file or ctx.experiment_err:
        return [_f("experiment", FAIL, "kind experiment without a readable experiment.json")]
    exp = ctx.experiment
    out = []
    runs = [rc for rc in ctx.runs if rc.run and rc.run.get("kind") == "experiment"]
    if any(rc.run["experiment"] != exp.get("experiment") for rc in runs):
        out.append(_f("experiment", FAIL, "a run names another experiment"))
    field = exp.get("field_changed", "")
    axis = exp.get("axis_changed")
    if axis not in CHANGEABLE:
        out.append(_f("experiment", FAIL, f"axis_changed {axis!r} is not one of {CHANGEABLE}"))
    if FIELD_AXIS.get(field) != axis:
        out.append(_f("experiment", FAIL, f"field_changed {field!r} belongs to {FIELD_AXIS.get(field) or 'no axis that may change'}, not to {axis!r}"))
    follows = [f["field"] for f in exp.get("follows_from", [])]
    moved_axes = {f["axis"] for f in exp.get("follows_from", [])}
    second = [f"{f['field']} ({f['axis']})" for f in exp.get("follows_from", []) if f["axis"] not in MAY_FOLLOW.get(axis, {}).get(f["field"], "")]
    if second:
        out.append(_f("experiment", FAIL, f"follows_from holds what does not follow from axis {axis} by necessity: {second[:4]}. That is a second factor"))
    expected_held = [a for a in AXES if a != axis and a not in moved_axes]
    if sorted(exp.get("held_fixed", [])) != sorted(expected_held):
        out.append(_f("experiment", FAIL, f"held_fixed must be {expected_held}"))
    if len(exp.get("values", [])) < 2:
        out.append(_f("experiment", FAIL, "values need at least 2 entries"))
    if axis == "F" and len(exp.get("values", [])) < 3:
        out.append(_f("experiment", FAIL, "a budget experiment needs 3 or more steps"))
    if exp.get("runs_per_task_and_value", 0) < 3:
        out.append(_f("experiment", FAIL, "runs_per_task_and_value must be 3 or more"))
    flats = {rc.id: _compared(rc.run, field) for rc in runs}
    if any(field not in f for f in flats.values()):
        out.append(_f("experiment", FAIL, f"field_changed {field!r} is not a config field of these runs"))
        return out
    refs = {}   # limits and prompts belong to the task, so a run is compared with a run of the same task
    for rc in runs:
        refs.setdefault(rc.run["task_id"], flats[rc.id])
    allowed = set([field] + follows)
    for rc in runs:
        rid, f, ref = rc.id, flats[rc.id], refs[rc.run["task_id"]]
        diff = {k for k in set(f) | set(ref) if f.get(k) != ref.get(k)}
        extra = diff - allowed
        if extra:
            out.append(_f("experiment", FAIL, f"{rid}: other fields differ too: {sorted(extra)[:5]}"))
        if any(f.get(k) == "unknown" or ref.get(k) == "unknown" for k in allowed | {field}):
            out.append(_f("experiment", FAIL, f"{rid}: a compared field is unknown: this is test, not an ablation"))
    values = {json.dumps(f.get(field), sort_keys=True) for f in flats.values()}
    if len(values) < 2:
        out.append(_f("experiment", FAIL, f"{field} does not differ across the runs"))
    declared = {json.dumps(v, sort_keys=True) for v in exp.get("values", [])}
    if declared != values:
        out.append(_f("experiment", FAIL, "the values in the runs differ from experiment.json values"))
    groups: dict[str, list] = {}
    for rc in runs:
        groups.setdefault(json.dumps(flatten(rc.run)[field], sort_keys=True), []).append(rc.run)
    if sorted({rc.run["task_id"] for rc in runs}) != sorted(set(exp.get("tasks", []))):
        out.append(_f("experiment", FAIL, "the tasks of the runs differ from the tasks in experiment.json"))
    if not any(all(not ctx.kind_of(rc)[2] for rc in runs if rc.run in rs) for rs in groups.values()):
        out.append(_f("experiment", FAIL, "no own baseline: one of the values must be the fixed setup"))
    over = [rc.id for rc in runs if rc.run["budget_turns"] is not None and rc.run["turns_used"] > rc.run["budget_turns"] + 1]   # Claude Code may count one more
    if over:
        out.append(_f("experiment", FAIL, f"more turns used than the declared budget: {over[:3]}"))
    held = [a for a in expected_held if a not in "JK" and any(rc.run["axes"].get(a) != runs[0].run["axes"].get(a) for rc in runs if rc.run["task_id"] == runs[0].run["task_id"])]
    if held:
        out.append(_f("experiment", FAIL, f"axes that should be held fixed differ: {held}"))
    task_sets = {}
    for v, rs in groups.items():
        counts: dict[str, int] = {}
        for r in rs:
            counts[r["task_id"]] = counts.get(r["task_id"], 0) + 1
        task_sets[v] = counts
    if len({tuple(sorted(c.items())) for c in task_sets.values()}) > 1:
        out.append(_f("experiment", FAIL, "the values do not cover the same tasks with the same repeats"))
    min_rep = exp.get("runs_per_task_and_value", 3)
    if any(n < min_rep for c in task_sets.values() for n in c.values()):
        out.append(_f("experiment", FAIL, f"fewer than {min_rep} runs per task and value"))
    starts = [rc.dir / "ledger.jsonl" for rc in runs]
    first = _first_run_start(starts)
    planned = exp.get("planned_at")
    if first is not None and planned:
        try:
            planned_epoch = calendar.timegm(time.strptime(planned, "%Y-%m-%dT%H:%M:%SZ"))
            if planned_epoch >= first:
                out.append(_f("experiment", FAIL, "planned_at is not before the first run started"))
        except ValueError:
            out.append(_f("experiment", FAIL, "planned_at is not a UTC time"))
    return out or [_f("experiment", PASS, f"{field}: {len(values)} values, same tasks and repeats, one factor")]


def _compared(run: dict, field: str) -> dict:
    """The compared fields of a run. A sampling seed that is just the run's own sample number is no setting."""
    flat = flatten(run)
    if field != "config.sampling_seed" and flat["config.sampling_seed"] == run["seed"]:
        flat["config.sampling_seed"] = "same_as_sample"
    return flat


def _first_run_start(ledgers) -> float | None:
    best = None
    for path in ledgers:
        try:
            first = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
            ts = float(first["ts"])
        except (OSError, ValueError, KeyError, IndexError):
            return None
        best = ts if best is None else min(best, ts)
    return best


@check
def c_run_ledger_started(ctx: Ctx):
    """Every run folder has the files the score comes from (ledger and result)."""
    out = []
    for rc in ctx.runs:
        if not ((rc.dir / "result.json").is_file() and (rc.dir / "ledger.jsonl").is_file()):
            out.append(_f("run.evidence", FAIL, f"{rc.id}: result.json or ledger.jsonl missing"))
    return out or [_f("run.evidence", PASS, f"{len(ctx.runs)} runs with result.json and ledger.jsonl")]


def run_checks(root, *, allow_fake: bool = False, bench_root=None, only=None) -> list[Finding]:
    """Run every check on the submission folder at root. Returns all findings in order."""
    ctx = Ctx(root, allow_fake=allow_fake, bench_root=bench_root)
    findings: list[Finding] = []
    for fn in CHECKS:
        if only and fn.__name__ not in only:
            continue
        try:
            findings += fn(ctx)
        except Exception as e:  # a crashing check fails loudly, it never passes silently
            findings.append(_f(fn.__name__, FAIL, f"check crashed: {type(e).__name__}: {e}"))
    return findings


def has_fail(findings) -> bool:
    return any(f.status == FAIL for f in findings)


def format_finding(f: Finding) -> str:
    label = {PASS: "ok", FAIL: "FAIL", FLAG: "flag", SKIP: "skip"}[f.status]
    return f"{label:<5} {f.id:<22} {f.note}"
