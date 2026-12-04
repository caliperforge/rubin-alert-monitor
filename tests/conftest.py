import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).parents[1]
# github.com/caliperforge/sky-schema e7c3aaa3fc65c1712c64dd08bb70808fc1ec3390, schema/object.json
SCHEMA = json.loads((ROOT / "tests" / "fixtures" / "sky-schema" / "object.json").read_text())


@pytest.fixture
def valid():
    return Draft202012Validator(SCHEMA).validate
