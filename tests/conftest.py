import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).parents[1]
# github.com/caliperforge/sky-schema 3f6a14303e8c0b2ee930c6ca18bd5bed6c681ffe, schema/object.json
SCHEMA = json.loads((ROOT / "tests" / "fixtures" / "sky-schema" / "object.json").read_text())


@pytest.fixture
def valid():
    return Draft202012Validator(SCHEMA).validate
