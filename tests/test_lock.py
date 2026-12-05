import tomllib
from pathlib import Path

ROOT = Path(__file__).parents[1]
LOCK = tomllib.loads((ROOT / "uv.lock").read_text())


def test_python_capped_below_3_14_while_bson_is_locked():
    # bson 0.5.10 is sdist-only and calls pkgutil.find_loader, removed in 3.14
    if any(p["name"] == "bson" for p in LOCK["package"]):
        assert "<3.14" in LOCK["requires-python"]
