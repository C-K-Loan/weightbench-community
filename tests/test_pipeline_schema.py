"""The strict report and board schemas, and the limits the schema language cannot express."""
import copy

from pipeline import common
from tests.test_pipeline_support import synthetic_report


def test_valid_report_has_no_errors():
    rep = synthetic_report()
    assert common.schema_errors(rep, "report.schema.json") == []
    assert common.report_limits_errors(rep) == []


def test_extra_key_is_refused():
    rep = synthetic_report()
    rep["note"] = "free text"
    assert common.schema_errors(rep, "report.schema.json")


def test_free_text_must_be_printable_ascii_and_short():
    rep = synthetic_report()
    rep["checks"][0]["note"] = "bad\x07note"
    assert common.schema_errors(rep, "report.schema.json")
    rep = synthetic_report()
    rep["checks"][0]["note"] = "x" * 301
    assert common.schema_errors(rep, "report.schema.json")


def test_score_range_and_file_names_are_limited_in_code():
    rep = synthetic_report()
    rep["runs"][0]["score_ours"] = 1.5
    assert any("score_ours" in e for e in common.report_limits_errors(rep))
    rep = synthetic_report()
    rep["runs"][0]["files"] = {"../evil.json": "b" * 64}
    assert common.report_limits_errors(rep)


def test_board_entry_with_bad_id_is_refused():
    board = {"schema": "wbc-board/0.1", "updated": "2027-01-01T00:00:00Z", "test_data": False, "changes": [],
             "entries": [{"id": "x<script>", "status": "pending"}]}
    assert common.schema_errors(board, "board.schema.json")


def test_crash_report_is_schema_valid():
    import argparse
    from pipeline import verify
    args = argparse.Namespace(pr=3, sha="d" * 40, author="someone", bench="/nonexistent", allow_fake=False)
    rep = verify.crash_report(args, "RuntimeError: boom \x01")
    assert common.schema_errors(rep, "report.schema.json") == []
    assert rep["verdict"] == "reject"
    assert "\x01" not in rep["checks"][0]["note"]
