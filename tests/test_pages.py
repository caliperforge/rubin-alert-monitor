import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
WORKFLOW = yaml.safe_load((ROOT / ".github" / "workflows" / "pages.yml").read_text())
JOB = WORKFLOW["jobs"]["deploy"]
STEPS = {step.get("name") or step["uses"].split("@")[0]: step for step in JOB["steps"]}


def test_triggers_on_push_to_main_and_after_daily():
    assert WORKFLOW[True]["push"] == {"branches": ["main"]}
    assert WORKFLOW[True]["workflow_run"] == {"workflows": ["daily"], "types": ["completed"]}


def test_deploys_after_daily_only_on_success():
    assert JOB["if"] == "github.event_name == 'push' || github.event.workflow_run.conclusion == 'success'"


def test_checkout_fetches_submodules():
    assert STEPS["actions/checkout"]["with"] == {"submodules": True}


def test_assemble_copies_site_and_only_the_page_data(tmp_path):
    for path in ["site/index.html", "site/app.js", "site/style.css", "site/sky-ui/tokens.css",
                 "data/views.json", "data/points.json", "data/objects/x.jsonl.gz"]:
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(path)
    subprocess.run(["bash", "-ec", STEPS["assemble"]["run"]], cwd=tmp_path, check=True)
    site = tmp_path / "_site"
    assert {str(p.relative_to(site)) for p in site.rglob("*") if p.is_file()} == {
        "index.html", "app.js", "style.css", "sky-ui/tokens.css", "data/views.json", "data/points.json"}
    assert sorted(p.name for p in (site / "data").iterdir()) == ["points.json", "views.json"]


def test_uploads_site_and_deploys_to_pages():
    assert STEPS["actions/upload-pages-artifact"] == {"uses": "actions/upload-pages-artifact@v3", "with": {"path": "_site"}}
    assert STEPS["actions/deploy-pages"] == {"uses": "actions/deploy-pages@v4", "id": "deployment"}
    assert JOB["environment"] == {"name": "github-pages", "url": "${{ steps.deployment.outputs.page_url }}"}
    assert WORKFLOW["permissions"] == {"contents": "read", "pages": "write", "id-token": "write"}
