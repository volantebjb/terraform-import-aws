"""Safety rules: a failed read must never turn into a cleanup candidate, and cleanup must never
touch the wrong account or lose a backup."""

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3
import pytest
from botocore.exceptions import ClientError

from aws_tf_import import cli
from aws_tf_import.classify import NOT_ATTACHED, NOT_USED, UNKNOWN, bucket_findings, classify
from aws_tf_import.cleanup import DESTROY, backup_path, plan_cleanup
from aws_tf_import.compare import compare
from aws_tf_import.discover import discover
from aws_tf_import.models import Inventory, Resource

EXAMPLE = Path(__file__).parent.parent / "examples"
AS_OF = datetime(2024, 12, 30, 12, tzinfo=UTC)
PUBLIC = "bucket policy allows any principal with no condition"


def _deny(*_: Any, **__: Any) -> Any:
    raise ClientError({"Error": {"Code": "AccessDenied"}}, "ListAccessKeys")


def test_unreadable_access_keys_make_the_user_unknown(
    aws: boto3.Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_client = aws.client

    def client(name: str, **kwargs: Any) -> Any:
        c = real_client(name, **kwargs)  # ty: ignore[no-matching-overload]
        if name == "iam":
            monkeypatch.setattr(c, "list_access_keys", _deny)
        return c

    monkeypatch.setattr(aws, "client", client)
    inv = discover(aws, services=("iam",))
    alice = inv.find("user", "alice")
    assert alice is not None
    assert alice.errors
    assert "cannot read access keys" in alice.errors[0]
    assert any(e.startswith("user alice:") for e in inv.errors)

    classify(inv, 90, datetime(2025, 7, 31, tzinfo=UTC))
    assert alice.status == UNKNOWN
    assert not alice.delete


def test_a_resource_with_errors_is_never_a_candidate() -> None:
    policy = Resource("policy", "p", "arn:p", {"attached_roles": []}, errors=["cannot read tags"])
    role = Resource("role", "r", data={"created": "2020-01-01"}, errors=["denied"])
    classify(Inventory("1", "now", [policy, role]), 90, AS_OF)
    assert policy.status == NOT_ATTACHED
    assert not policy.delete
    assert "kept: read errors" in policy.reason
    assert role.status == UNKNOWN
    assert not role.delete


def test_role_reason_names_the_400_day_limit() -> None:
    role = Resource("role", "r", data={"last_used": None, "created": "2020-01-01"})
    classify(Inventory("1", "now", [role]), 90, AS_OF)
    assert role.status == NOT_USED
    assert "400 days" in role.reason


def test_any_principal_in_a_list_is_public() -> None:
    policy = {"Statement": [{"Effect": "Allow", "Principal": {"AWS": ["arn:x", "*"]}}]}
    assert PUBLIC in bucket_findings({"policy": policy})
    service = {"Statement": [{"Effect": "Allow", "Principal": {"Service": "s3.amazonaws.com"}}]}
    assert PUBLIC not in bucket_findings({"policy": service})


def test_a_broken_state_file_is_reported(tmp_path: Path) -> None:
    bad = tmp_path / "bad.tfstate"
    bad.write_text("{ not json")
    result = compare(Inventory.load(EXAMPLE / "classified.json"), states=[bad])
    assert len(result.unreadable) == 1
    assert "bad.tfstate" in result.unreadable[0]


@pytest.fixture
def tf(tmp_path: Path) -> Path:
    target = tmp_path / "tf"
    shutil.copytree(EXAMPLE / "terraform", target)
    return target


def test_cleanup_refuses_another_account(tf: Path) -> None:
    inv = Inventory.load(EXAMPLE / "classified.json")
    inv.account_id = "999999999999"
    with pytest.raises(ValueError, match="account"):
        plan_cleanup(inv, tf, DESTROY)


def test_backups_are_never_overwritten(tf: Path) -> None:
    roles = tf / "iam_roles.tf"
    first = backup_path(roles)
    assert first.name == "iam_roles.tf.bak"
    first.write_text("first")
    second = backup_path(roles)
    assert second.name == "iam_roles.tf.1.bak"
    plan_cleanup(Inventory.load(EXAMPLE / "classified.json"), tf, DESTROY, apply=True)
    assert first.read_text() == "first"
    assert second.exists()


def test_discover_exits_1_when_reads_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    inv = Inventory("1", "now", errors=["bucket b: get_bucket_policy failed: AccessDenied"])
    monkeypatch.setattr(cli, "make_session", lambda profile, region: None)
    monkeypatch.setattr(cli, "discover", lambda *a: inv)
    out = tmp_path / "inv.json"
    assert cli.main(["discover", "--out", str(out)]) == 1
    assert json.loads(out.read_text())["errors"]
    assert "some reads failed" in capsys.readouterr().err
