import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

ROOT = Path(__file__).parents[1]
WORKFLOW = yaml.safe_load((ROOT / ".github" / "workflows" / "pages.yml").read_text())
JOB = WORKFLOW["jobs"]["deploy"]
STEPS = {step.get("name") or step["uses"].split("@")[0]: step for step in JOB["steps"]}


def test_triggers_on_push_to_main_and_after_daily():
    assert WORKFLOW[True]["push"] == {"branches": ["main"]}
    assert WORKFLOW[True]["workflow_run"] == {"workflows": ["daily"], "types": ["completed"]}


@pytest.mark.parametrize("event_name,conclusion,deploys", [
    ("push", None, True),
    ("workflow_run", "success", True),
    ("workflow_run", "failure", True),
    ("workflow_run", "cancelled", False),
])
def test_deploys_after_push_and_finished_daily_but_not_cancelled(event_name, conclusion, deploys):
    github = SimpleNamespace(event_name=event_name, event=SimpleNamespace(workflow_run=SimpleNamespace(conclusion=conclusion)))
    assert eval(JOB["if"].replace("||", " or "), {"__builtins__": {}}, {"github": github}) is deploys


def test_checkout_fetches_submodules():
    assert STEPS["actions/checkout"]["with"] == {"submodules": True}


def test_assemble_copies_the_web_page_and_packs_the_far_data(tmp_path):
    import json
    import shutil
    (tmp_path / "web").mkdir()
    (tmp_path / "web/index.html").write_text("web/index.html")
    (tmp_path / "web/og.png").write_bytes(b"png")
    shutil.copy(ROOT / "web/far.py", tmp_path / "web/far.py")
    (tmp_path / "alert_monitor").mkdir()
    shutil.copy(ROOT / "alert_monitor/fields.json", tmp_path / "alert_monitor/fields.json")
    (tmp_path / "data/objects").mkdir(parents=True)
    (tmp_path / "data/points.json").write_text(json.dumps({"date": "2026-11-28", "labels": ["agn", "moving", "sn", "unknown", "variable"],
        "field": [0], "dx": [0.1], "dy": [-0.2], "first": [61000.5], "days": [12], "n": [3], "fink": [2], "alerce": [None],
        "score": [0.5], "id": ["313875415113400364"]}))
    subprocess.run(["bash", "-ec", STEPS["assemble"]["run"]], cwd=tmp_path, check=True)
    site = tmp_path / "_site"
    assert {str(p.relative_to(site)) for p in site.rglob("*") if p.is_file()} == {
        "index.html", "og.png", "data/far.json", "data/far.bin.gz"}
    assert json.loads((site / "data/far.json").read_text())["count"] == 1


def test_uploads_site_and_deploys_to_pages():
    assert STEPS["actions/upload-pages-artifact"] == {"uses": "actions/upload-pages-artifact@v3", "with": {"path": "_site"}}
    assert STEPS["actions/deploy-pages"] == {"uses": "actions/deploy-pages@v4", "id": "deployment"}
    assert JOB["environment"] == {"name": "github-pages", "url": "${{ steps.deployment.outputs.page_url }}"}
    assert WORKFLOW["permissions"] == {"contents": "read", "pages": "write", "id-token": "write"}
