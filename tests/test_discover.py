from typing import Any

import boto3

from aws_tf_import.discover import discover
from aws_tf_import.discover_iam import NameFilter, policy_doc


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


def test_name_filters(aws: boto3.Session) -> None:
    found = by_key(discover(aws, include="^app", exclude="logs"))
    assert "role:app-server" in found
    assert "user:alice" not in found
    keep = NameFilter()
    assert keep("anything")


def test_policy_doc_decodes_url_encoded_text() -> None:
    assert policy_doc("%7B%22Version%22%3A%20%222012-10-17%22%7D") == {"Version": "2012-10-17"}
    assert policy_doc({"a": 1}) == {"a": 1}
