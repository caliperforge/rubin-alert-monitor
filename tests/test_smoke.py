import os
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
SMOKE = yaml.safe_load((WORKFLOWS / "smoke.yml").read_text())
JOB = SMOKE["jobs"]["smoke"]
DAILY = yaml.safe_load((WORKFLOWS / "daily.yml").read_text())["jobs"]["daily"]["steps"]


def test_steps_are_daily_without_the_commit():
    assert JOB["steps"] == [s for s in DAILY if "git push" not in s.get("run", "")]
    assert len(JOB["steps"]) == len(DAILY) - 1
    assert not any(git in s.get("run", "") for s in JOB["steps"] for git in ("git commit", "git push"))


def test_runs_on_push_to_main_and_dispatch_capped_and_read_only():
    assert SMOKE[True] == {"push": {"branches": ["main"]}, "workflow_dispatch": None}
    assert SMOKE["permissions"] == {"contents": "read"}
    assert (JOB["timeout-minutes"], JOB["env"]) == (15, {"ALERT_MONITOR_LIMIT": "5", "ALERT_MONITOR_SMOKE": "1"})
    assert "env" not in yaml.safe_load((WORKFLOWS / "daily.yml").read_text())["jobs"]["daily"]


def test_failed_steps_names_the_failure_and_fails_the_run():
    failed = next(s for s in JOB["steps"] if s.get("name") == "failed steps")
    assert failed["if"] == "always()"
    outcomes = re.sub(
        r"\$\{\{ steps\.(\w+)\.outcome \}\}", lambda m: "failure" if m[1] == "views" else "success", failed["env"]["OUTCOMES"]
    )
    env = {**os.environ, "OUTCOMES": outcomes}
    done = subprocess.run(["bash", "-ec", failed["run"]], check=False, env=env, capture_output=True, text=True)
    assert (done.returncode, done.stdout) == (1, "failed: views\n")
