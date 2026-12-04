import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).parents[1]
# github.com/caliperforge/sky-schema f724912b636814df6cf3b587f9bc90da9311fbc7, schema/object.json
SCHEMA = json.loads((ROOT / "tests" / "fixtures" / "sky-schema" / "object.json").read_text())


@pytest.fixture
def valid():
    return Draft202012Validator(SCHEMA).validate
