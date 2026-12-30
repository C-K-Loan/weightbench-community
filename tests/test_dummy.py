from wbc import dummy


def test_dummy_is_known_and_a_changed_one_is_not(tmp_path):
    root = dummy.make("some-user", tmp_path)
    assert root.parent.name == "some-user" and "SUBMITTER" not in "".join(p.read_text() for p in root.rglob("*.json"))
    files = dummy._evidence(next((root / "runs").iterdir()))
    assert dummy.is_dummy({**files, "run.json": "x"}) and not dummy.is_dummy({**files, "result.json": "0" * 64}) and not dummy.is_dummy({**files, "extra.json": "1"})
