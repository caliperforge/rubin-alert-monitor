import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
STEPS = yaml.safe_load((ROOT / ".github" / "workflows" / "daily.yml").read_text())["jobs"]["daily"]["steps"]
COMMIT = next(s for s in STEPS if "git push" in s.get("run", ""))
ADD = next(line for line in COMMIT["run"].splitlines() if line.startswith("git add"))


def add(repo):
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    done = subprocess.run(["bash", "-ec", ADD], check=False, cwd=repo, capture_output=True, text=True)
    staged = subprocess.run(
        ["git", "diff", "--cached", "--name-only"], cwd=repo, capture_output=True, text=True, check=True
    )
    return done.returncode, staged.stdout.split()


def test_add_stages_the_listed_paths_that_exist_and_nothing_else(tmp_path):
    listed = [
        "data/snapshots/a.json",
        "data/objects/b.json",
        "results/c.json",
        "data/views.json",
        "data/points.json",
        "data/picks/d.json",
    ]
    for name in [*listed, "data/other.txt"]:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("{}")
    assert add(tmp_path) == (0, sorted(listed))


def test_add_stages_nothing_when_no_listed_path_exists(tmp_path):
    assert add(tmp_path) == (0, [])
