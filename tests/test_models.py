import json
from pathlib import Path

import pytest

from aws_tf_import.models import Inventory, Resource


def test_round_trip(tmp_path: Path) -> None:
    inv = Inventory("1", "now", [Resource("role", "r", "arn")])
    inv.save(tmp_path / "x" / "inv.json")
    loaded = Inventory.load(tmp_path / "x" / "inv.json")
    assert loaded.resources[0].key == "role:r"
    assert loaded.resources[0].service == "iam"
    assert loaded.find("role", "r") is not None
    assert loaded.find("role", "nope") is None


def test_rejects_other_schema_and_unknown_kind(tmp_path: Path) -> None:
    path = tmp_path / "inv.json"
    path.write_text(json.dumps({"schema_version": 99}))
    with pytest.raises(ValueError, match="schema_version"):
        Inventory.load(path)
    bad = {"schema_version": 1, "resources": [{"kind": "vpc", "name": "x"}]}
    path.write_text(json.dumps(bad))
    with pytest.raises(ValueError, match="unknown resource kind"):
        Inventory.load(path)
