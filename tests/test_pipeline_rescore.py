"""Re-scoring with the benchmark's grader must equal the submitted result.json s_wb (1e-6) for the real runs."""
import json

import pytest

from pipeline import rescore
from tests.test_pipeline_support import BENCH, REAL_RUNS, bench_available, workdir

pytestmark = pytest.mark.skipif(not bench_available(), reason="benchmark checkout not present")


@pytest.fixture(scope="module")
def bench():
    return rescore.load_bench(BENCH)


@pytest.mark.parametrize("task", REAL_RUNS)
def test_real_run_matches_result_json(bench, task):
    rid = f"{task}__claude-haiku-5-5__s0__r62"
    run_dir = BENCH / "runs" / rid
    result = json.loads((run_dir / "result.json").read_text())
    level = result.get("level")
    rs = rescore.score_run(bench, run_dir, BENCH / "artifacts", workdir("rescore"), task, 0, level)
    assert abs(rs.score - result["s_wb"]) <= 1e-6, (task, rs.score, result["s_wb"])
    assert rs.valid == result["valid"]


def test_benchmark_checkout_is_not_written(bench):
    """Grading copies the artifacts; nothing under the benchmark checkout changes (checked by mtime listing)."""
    art = BENCH / "artifacts" / "TR05-DEAD-001" / "seed0"
    before = sorted((p.relative_to(BENCH).as_posix(), p.stat().st_mtime_ns) for p in art.rglob("*"))
    run_dir = BENCH / "runs" / "TR05-DEAD-001__claude-haiku-5-5__s0__r62"
    rescore.score_run(bench, run_dir, BENCH / "artifacts", workdir("rescore2"), "TR05-DEAD-001", 0, None)
    after = sorted((p.relative_to(BENCH).as_posix(), p.stat().st_mtime_ns) for p in art.rglob("*"))
    assert before == after


def test_bench_commit_is_read_without_git():
    assert rescore.bench_commit(BENCH) == rescore.EXPECTED_BENCH_COMMIT


def test_unknown_task_is_refused(bench):
    from pipeline.rescore import RescoreError
    run_dir = BENCH / "runs" / "TR05-DEAD-001__claude-haiku-5-5__s0__r62"
    with pytest.raises(RescoreError):
        rescore.score_run(bench, run_dir, BENCH / "artifacts", workdir("rescore3"), "TR99-NOPE-001", 0, None)
