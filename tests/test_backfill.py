from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).parents[1] / ".github" / "workflows"


def test_dispatch_only_backfill_commits_objects_before_failing_and_removes_key():
    flow = yaml.safe_load((WORKFLOWS / "backfill.yml").read_text())
    daily = yaml.safe_load((WORKFLOWS / "daily.yml").read_text())["jobs"]["daily"]["steps"]
    job = flow["jobs"]["backfill"]
    steps = job["steps"]
    named = {step.get("name") or step.get("id"): step for step in steps}
    ingest = named["ingest_all"]
    commit = next(step for step in steps if "git add" in step.get("run", ""))
    fail = next(step for step in steps if step.get("if") == "steps.ingest_all.outcome == 'failure'")
    assert flow[True] == {"workflow_dispatch": None}
    assert job["timeout-minutes"] == 360
    assert ingest["run"] == "uv run python -m alert_monitor.ingest_all --backfill"
    assert ingest["env"] == next(step for step in daily if step.get("id") == "ingest_all")["env"]
    assert ingest["continue-on-error"] is True
    assert steps.index(named["gcp key"]) + 1 == steps.index(ingest)
    assert [line for line in commit["run"].splitlines() if "git add" in line] == ["git add data/objects"]
    assert steps.index(ingest) < steps.index(commit) < steps.index(fail)
    assert (steps[-1]["name"], steps[-1]["if"]) == ("remove gcp key", "always()")
