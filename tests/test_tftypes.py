import json
from pathlib import Path

import pytest

from aws_tf_import import cli, tftypes
from aws_tf_import.generate import Generator
from aws_tf_import.hcl import Block
from aws_tf_import.models import Inventory, Resource

README = Path(__file__).parent.parent / "README.md"
EXAMPLE = Path(__file__).parent.parent / "examples" / "terraform" / "aws-tf-import.json"


def test_readme_lists_the_registry() -> None:
    assert tftypes.render_table() in README.read_text(encoding="utf-8")


def test_example_uses_only_registered_types() -> None:
    entries = json.loads(EXAMPLE.read_text(encoding="utf-8"))["entries"]
    used = {e["address"].split(".")[0] for e in entries}
    assert used <= set(tftypes.TYPES)


def test_get_refuses_unknown_types_and_wrong_owners() -> None:
    assert tftypes.get("aws_iam_role", "role").top_level
    with pytest.raises(ValueError, match="registry"):
        tftypes.get("aws_vpc", "role")
    with pytest.raises(ValueError, match="belongs to kind"):
        tftypes.get("aws_iam_role", "bucket")


def test_generator_refuses_an_unregistered_type() -> None:
    gen = Generator(Inventory("1", "now"), "us-east-1")
    with pytest.raises(ValueError, match="registry"):
        gen.add(Resource("role", "r"), "aws_iam_role_typo", "r", Block(""), "r")


def test_types_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["types"]) == 0
    assert "`aws_s3_bucket_versioning` | bucket" in capsys.readouterr().out
