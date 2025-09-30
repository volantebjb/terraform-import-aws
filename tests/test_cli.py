from pathlib import Path

import boto3
import pytest

from aws_tf_import import cli
from aws_tf_import.models import Inventory


def run(*args: str | Path) -> int:
    return cli.main([str(a) for a in args])


def test_discover_writes_an_inventory(
    aws: boto3.Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "make_session", lambda profile, region: aws)
    inv = tmp_path / "inventory.json"

    assert run("discover", "--out", inv) == 0
    assert Inventory.load(inv).find("role", "app-server")


def test_argument_errors(tmp_path: Path) -> None:
    inv = tmp_path / "inv.json"
    Inventory("1", "now").save(inv)
    with pytest.raises(SystemExit):
        run("discover", "--services", "ec2")
