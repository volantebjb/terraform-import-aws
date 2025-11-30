from pathlib import Path
from typing import Any

import boto3
import pytest

from aws_tf_import import cli
from aws_tf_import.models import Inventory


def run(*args: str | Path) -> int:
    return cli.main([str(a) for a in args])


def test_full_pipeline_against_moto(
    aws: boto3.Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    monkeypatch.setattr(cli, "make_session", lambda profile, region: aws)
    inv, tf = tmp_path / "inventory.json", tmp_path / "tf"

    assert run("discover", "--out", inv) == 0
    assert run("-v", "classify", "--inventory", inv, "--report", tmp_path / "r.md",
               "--csv", tmp_path / "r.csv", "--as-of", "2025-07-31") == 0  # fmt: skip
    classified = Inventory.load(inv)
    assert classified.classified_at.startswith("2025-07-31")
    assert "kind,name,arn,status" in (tmp_path / "r.csv").read_text()
    assert "Cleanup candidates" in (tmp_path / "r.md").read_text()

    assert run("generate", "--inventory", inv, "--out-dir", tf) == 0
    assert (tf / "imports.tf").exists()

    assert run("compare", "--inventory", inv, "--tf-dir", tf, "--json", tmp_path / "c.json") == 0
    assert "Not in Terraform (to import) | 0" in capsys.readouterr().out

    assert run("generate", "--inventory", inv, "--out-dir", tmp_path / "again",
               "--existing-tf", tf, "--skip-candidates") == 0  # fmt: skip
    assert "already managed" in capsys.readouterr().out
    assert not (tmp_path / "again" / "imports.tf").exists()

    assert run("cleanup", "--inventory", inv, "--tf-dir", tf, "--report", tmp_path / "p.md") == 0
    assert "preview only" in (tmp_path / "p.md").read_text()


def test_argument_errors(tmp_path: Path) -> None:
    inv = tmp_path / "inv.json"
    Inventory("1", "now").save(inv)
    with pytest.raises(SystemExit, match="--tf-dir"):
        run("compare", "--inventory", inv)
    with pytest.raises(SystemExit, match="not classified"):
        run("cleanup", "--inventory", inv)
    with pytest.raises(SystemExit):
        run("discover", "--services", "ec2")
    with pytest.raises(SystemExit):
        run("classify", "--as-of", "")
