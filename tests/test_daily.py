import os
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
STEPS = yaml.safe_load((ROOT / ".github" / "workflows" / "daily.yml").read_text())["jobs"]["daily"]["steps"]
NAMED = {step.get("name") or step.get("id"): step for step in STEPS}


def test_gcp_key_written_for_ingest_all_and_removed_always(tmp_path):
    write, ingest_all, remove = NAMED["gcp key"], NAMED["ingest_all"], STEPS[-1]
    assert STEPS.index(write) + 1 == STEPS.index(ingest_all)
    assert write["env"] == {"GCP_RUBIN_KEY": "${{ secrets.GCP_RUBIN_KEY }}"}
    assert ingest_all["env"] == {
        "LASAIR_LSST_TOKEN": "${{ secrets.LASAIR_LSST_TOKEN }}",
        "GOOGLE_APPLICATION_CREDENTIALS": "${{ runner.temp }}/gcp-rubin-key.json",
        "GOOGLE_CLOUD_PROJECT": "caliperforge-rubin",
    }
    assert ingest_all["continue-on-error"] is True
    assert (remove["name"], remove["if"]) == ("remove gcp key", "always()")
    env = {**os.environ, "RUNNER_TEMP": str(tmp_path), "GCP_RUBIN_KEY": '{"type": "service_account"}'}
    done = subprocess.run(["bash", "-ec", write["run"]], env=env, capture_output=True, text=True, check=True)
    assert (done.stdout, done.stderr) == ("", "")
    assert (tmp_path / "gcp-rubin-key.json").read_text() == env["GCP_RUBIN_KEY"]
    subprocess.run(["bash", "-ec", remove["run"]], env=env, check=True)
    assert not (tmp_path / "gcp-rubin-key.json").exists()


def test_truthfirst_follows_tns_and_fails_the_run_after_commit():
    truthfirst = NAMED["truthfirst"]
    tns = next(s for s in STEPS if s.get("run") == "uv run python -m alert_monitor.tns")
    assert STEPS.index(tns) + 1 == STEPS.index(truthfirst)
    assert truthfirst["run"] == "uv run python -m alert_monitor.truthfirst"
    assert truthfirst["env"] == NAMED["ingest_all"]["env"]
    assert truthfirst["continue-on-error"] is True
    commit = next(s for s in STEPS if "git push" in s.get("run", ""))
    assert " data/truthfirst " in commit["run"]
    assert STEPS[STEPS.index(commit) + 1] is NAMED["failed steps"]
    assert "truthfirst=${{ steps.truthfirst.outcome }}" in NAMED["failed steps"]["env"]["OUTCOMES"]


def test_every_step_from_the_snapshot_continues_and_the_commit_always_runs():
    commit = next(s for s in STEPS if "git push" in s.get("run", ""))
    ingest = next(s for s in STEPS if s.get("run") == "uv run python -m alert_monitor.ingest")
    assert STEPS[STEPS.index(ingest) - 1] == {"uses": "astral-sh/setup-uv@v6"}
    derived = STEPS[STEPS.index(ingest) : STEPS.index(commit)]
    assert [s["id"] for s in derived] == [
        "ingest", "gcp_key", "ingest_all", "tns", "truthfirst", "bts", "truth", "completeness", "scores", "labels", "views", "points", "hosts", "picks"
    ]
    assert all(s["continue-on-error"] is True for s in derived)
    assert commit["if"] == "always()"


def test_failed_steps_lists_every_continue_on_error_step_and_names_each_failure():
    commit = next(s for s in STEPS if "git push" in s.get("run", ""))
    failed = STEPS[STEPS.index(commit) + 1]
    assert (failed["name"], failed["if"]) == ("failed steps", "always()")
    ids = [s["id"] for s in STEPS if s.get("continue-on-error")]
    assert failed["env"]["OUTCOMES"] == " ".join(f"{i}=${{{{ steps.{i}.outcome }}}}" for i in ids)

    def run(outcomes):
        env = {**os.environ, "OUTCOMES": re.sub(
            r"\$\{\{ steps\.(\w+)\.outcome \}\}", lambda m: outcomes.get(m[1], "success"), failed["env"]["OUTCOMES"]
        )}
        return subprocess.run(["bash", "-ec", failed["run"]], check=False, env=env, capture_output=True, text=True)

    done = run({"views": "failure", "picks": "failure"})
    assert (done.returncode, done.stdout) == (1, "failed: views picks\n")
    done = run({"ingest": "failure"})
    assert (done.returncode, done.stdout) == (1, "failed: ingest\n")
    done = run({"hosts": "skipped", "picks": "skipped"})
    assert (done.returncode, done.stdout) == (0, "")


def test_completeness_runs_between_tns_and_commit_and_continues_on_error():
    completeness = NAMED["completeness"]
    tns = next(s for s in STEPS if s.get("run") == "uv run python -m alert_monitor.tns")
    commit = next(s for s in STEPS if "git push" in s.get("run", ""))
    assert STEPS.index(tns) < STEPS.index(completeness) < STEPS.index(commit)
    assert completeness["run"] == "uv run python -m alert_monitor.completeness"
    assert completeness["env"] == {"LASAIR_LSST_TOKEN": "${{ secrets.LASAIR_LSST_TOKEN }}"}
    assert completeness["continue-on-error"] is True
    assert " results " in commit["run"]


def test_bts_runs_between_truthfirst_and_truth_and_is_committed():
    runs = [step.get("run") for step in STEPS]
    bts = runs.index("uv run python -m alert_monitor.bts")
    assert STEPS.index(NAMED["truthfirst"]) + 1 == bts == runs.index("uv run python -m alert_monitor.truth") - 1
    commit = next(s for s in STEPS if "git push" in s.get("run", ""))
    assert " data/bts " in commit["run"]


def test_picks_runs_after_hosts_before_commit_and_is_committed():
    runs = [step.get("run", "") for step in STEPS]
    hosts = next(i for i, run in enumerate(runs) if run.startswith("uv run python -m alert_monitor.hosts "))
    commit = next(i for i, run in enumerate(runs) if "git push" in run)
    assert runs[hosts + 1] == "uv run python -m alert_monitor.picks"
    assert hosts + 2 == commit
    assert " data/picks" in runs[commit]


def test_checkout_holds_every_commit_so_bts_names_the_kept_file_date():
    assert STEPS[0] == {"uses": "actions/checkout@v4", "with": {"fetch-depth": 0, "filter": "blob:none"}}
