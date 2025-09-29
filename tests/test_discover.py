from typing import Any

import boto3
from botocore.exceptions import ClientError

from aws_tf_import.discover import discover
from aws_tf_import.discover_iam import NameFilter, policy_doc
from aws_tf_import.discover_s3 import _read_bucket, bucket_region, plain


def by_key(inventory: Any) -> dict[str, Any]:
    return {r.key: r for r in inventory.resources}


def test_discovers_hand_made_iam_and_skips_service_linked(aws: boto3.Session) -> None:
    inv = discover(aws)
    found = by_key(inv)
    assert inv.account_id == "123456789012"
    assert inv.errors == []
    assert "role:AWSServiceRoleForSupport" not in found
    assert {"role:app-server", "role:old-batch", "user:alice", "group:developers"} <= set(found)

    role = found["role:app-server"].data
    assert role["description"] == "App servers"
    assert role["max_session_duration"] == 7200
    assert role["tags"] == {"team": "platform"}
    assert set(role["inline_policies"]) == {"inline-logs"}
    assert "arn:aws:iam::aws:policy/ReadOnlyAccess" in role["attached_policies"]
    assert found["role:old-batch"].data["path"] == "/batch/"


def test_policy_attachments_and_users(aws: boto3.Session) -> None:
    found = by_key(discover(aws))
    policy = found["policy:read-logs"].data
    assert policy["attached_roles"] == ["app-server", "old-batch"]
    assert policy["attached_groups"] == ["developers"]
    assert policy["document"]["Statement"][0]["Sid"] == "ReadLogs"
    assert found["policy:unused-policy"].data["attached_roles"] == []
    # AWS managed policies are not imported.
    assert not any(k.startswith("policy:ReadOnly") for k in found)

    alice = found["user:alice"].data
    assert alice["groups"] == ["developers"]
    assert set(alice["inline_policies"]) == {"alice-extra"}
    assert alice["access_key_last_used"] is None
    assert found["instance_profile:app-server"].data["roles"] == ["app-server"]


def test_discovers_buckets_in_their_own_region(aws: boto3.Session) -> None:
    found = by_key(discover(aws, services=("s3",)))
    assert set(found) == {"bucket:app-logs", "bucket:eu-public-site"}
    logs = found["bucket:app-logs"].data
    assert logs["region"] == "us-east-1"
    assert logs["versioning"] == "Enabled"
    assert logs["has_objects"] is True
    assert logs["tags"] == {"team": "platform"}
    assert logs["public_access_block"]["BlockPublicAcls"] is True
    assert logs["lifecycle_rules"][0]["ID"] == "expire-old"
    rule = logs["encryption_rules"][0]["ApplyServerSideEncryptionByDefault"]
    assert rule["SSEAlgorithm"] == "aws:kms"
    assert logs["policy"]["Statement"][0]["Sid"] == "DenyHttp"

    site = found["bucket:eu-public-site"].data
    assert site["region"] == "eu-west-1"
    assert site["public_access_block"] is None
    assert site["has_objects"] is False


def test_name_filters(aws: boto3.Session) -> None:
    found = by_key(discover(aws, include="^app", exclude="logs"))
    assert "role:app-server" in found
    assert "bucket:app-logs" not in found
    assert "user:alice" not in found
    keep = NameFilter()
    assert keep("anything")


def test_policy_doc_decodes_url_encoded_text() -> None:
    assert policy_doc("%7B%22Version%22%3A%20%222012-10-17%22%7D") == {"Version": "2012-10-17"}
    assert policy_doc({"a": 1}) == {"a": 1}


class FakeS3:
    """Answers like a bucket where every read is denied."""

    def __init__(self, location: str | None = None) -> None:
        self.location = location

    def get_bucket_location(self, Bucket: str) -> dict[str, Any]:
        return {"LocationConstraint": self.location}

    def __getattr__(self, name: str) -> Any:
        def denied(**_: Any) -> Any:
            raise ClientError({"Error": {"Code": "AccessDenied"}}, name)

        return denied


def test_bucket_region_names() -> None:
    assert bucket_region(FakeS3(None), "b") == "us-east-1"
    assert bucket_region(FakeS3("EU"), "b") == "eu-west-1"
    assert bucket_region(FakeS3("ap-south-1"), "b") == "ap-south-1"


def test_denied_reads_become_errors_not_crashes() -> None:
    errors: list[str] = []
    bucket = _read_bucket(FakeS3(), "locked", "us-east-1", None, errors)
    assert bucket.data["has_objects"] is None
    assert bucket.data["policy"] is None
    assert any("get_bucket_policy failed: AccessDenied" in e for e in errors)
    assert any("cannot list objects" in e for e in errors)


def test_plain_turns_datetimes_into_text() -> None:
    from datetime import UTC, datetime

    value = {"a": [datetime(2025, 1, 17, tzinfo=UTC)]}
    assert plain(value) == {"a": ["2025-01-17T00:00:00Z"]}
