import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).parents[1]
# github.com/caliperforge/sky-schema e1e45199fae1a53777e824b29f600991ce8a89bc, schema/object.json
SCHEMA = json.loads((ROOT / "tests" / "fixtures" / "sky-schema" / "object.json").read_text())


@pytest.fixture
def valid():
    return Draft202012Validator(SCHEMA).validate
