from wbc import dummy


def test_dummy_is_known_and_a_changed_one_is_not(tmp_path):
    root = dummy.make("some-user", tmp_path)
    assert root.parent.name == "some-user" and "SUBMITTER" not in "".join(p.read_text() for p in root.rglob("*.json"))
    files = dummy._evidence(next((root / "runs").iterdir()))
    assert dummy.is_dummy({**files, "run.json": "x"}) and not dummy.is_dummy({**files, "result.json": "0" * 64}) and not dummy.is_dummy({**files, "extra.json": "1"})


def test_dummy_follows_the_current_rules(tmp_path):
    """New rules must not break the first thing every contributor does. This part needs no benchmark checkout."""
    import json
    from wbc import fingerprint
    root = dummy.make("someone", tmp_path); run_dir = next((root / "runs").iterdir()); run = json.loads((run_dir / "run.json").read_text())
    assert run["fingerprints"] == fingerprint.of_run(run_dir) and run["system_sha256"] == fingerprint.system_sha256(run, released_sha=run["prompt_sha256"])
