from datetime import UTC, datetime
from pathlib import Path

import pytest

from aws_tf_import.classify import (
    ATTACHED,
    ATTACHED_TO_STALE,
    ATTACHED_TO_UNUSED,
    EMPTY,
    NEW,
    NOT_ATTACHED,
    NOT_USED,
    STALE,
    UNKNOWN,
    USED,
    bucket_findings,
    classify,
    usage_status,
)
from aws_tf_import.models import Inventory, Resource

FIXTURE = Path(__file__).parent / "fixtures" / "inventory.json"
AS_OF = datetime(2024, 12, 30, 12, tzinfo=UTC)


@pytest.fixture
def classified() -> dict[str, Resource]:
    inv = classify(Inventory.load(FIXTURE), 90, AS_OF)
    assert inv.stale_days == 90
    return {r.key: r for r in inv.resources}


def test_roles_follow_the_90_day_rule(classified: dict[str, Resource]) -> None:
    assert classified["role:app-server"].status == USED
    assert classified["role:old-batch"].status == STALE
    assert classified["role:new-ci"].status == NEW
    assert classified["role:legacy-etl"].status == NOT_USED
    assert [k for k, r in classified.items() if r.kind == "role" and r.delete] == [
        "role:legacy-etl"
    ]


def test_policies(classified: dict[str, Resource]) -> None:
    assert classified["policy:read-logs"].status == ATTACHED
    assert classified["policy:unused-policy"].status == NOT_ATTACHED
    assert classified["policy:etl-only"].status == ATTACHED_TO_UNUSED
    assert classified["policy:etl-only"].delete
    assert not classified["policy:read-logs"].delete


def test_instance_profiles_groups_buckets(classified: dict[str, Resource]) -> None:
    assert classified["instance_profile:legacy-etl"].delete
    assert not classified["instance_profile:app-server"].delete
    assert classified["group:empty-group"].status == EMPTY
    assert not classified["group:empty-group"].delete
    site = classified["bucket:eu-public-site"]
    assert site.status == EMPTY
    assert not site.delete
    assert "bucket policy allows any principal with no condition" in site.findings
    assert classified["bucket:app-logs"].findings == []


def test_usage_status_edges() -> None:
    cutoff = datetime(2024, 9, 16, tzinfo=UTC)
    assert usage_status(None, None, cutoff)[0] == NOT_USED
    assert usage_status(cutoff, None, cutoff)[0] == USED


def _policy(roles: list[str], **extra: object) -> Resource:
    data = {"attached_roles": roles, "attached_users": [], "attached_groups": [], **extra}
    return Resource("policy", "p", "arn:p", data)


def _role(name: str, last_used: str | None) -> Resource:
    return Resource("role", name, data={"last_used": last_used, "created": "2020-01-01"})


def test_policy_on_stale_and_unused_roles_is_kept() -> None:
    inv = Inventory(
        "1",
        "now",
        [
            _role("stale", "2024-01-17T00:00:00+00:00"),
            _role("unused", None),
            _policy(["stale", "unused"]),
        ],
    )
    policy = classify(inv, 90, AS_OF).find("policy", "p")
    assert policy is not None
    assert policy.status == ATTACHED_TO_STALE
    assert not policy.delete


def test_boundary_and_unknown_roles_count_as_used() -> None:
    inv = Inventory("1", "now", [_policy([], boundary_usage_count=2)])
    assert classify(inv, 90, AS_OF).resources[0].status == ATTACHED
    inv = Inventory("1", "now", [_role("unused", None), _policy(["unused", "outside"])])
    assert classify(inv, 90, AS_OF).resources[1].status == ATTACHED


def test_users_use_the_latest_activity_and_empty_profiles() -> None:
    user = Resource(
        "user",
        "u",
        data={
            "password_last_used": "2024-01-17T00:00:00Z",
            "access_key_last_used": "2024-12-25T00:00:00Z",
        },
    )
    profile = Resource("instance_profile", "ip", data={"roles": []})
    bucket = Resource("bucket", "b", data={"has_objects": None})
    classify(Inventory("1", "now", [user, profile, bucket]), 90, AS_OF)
    assert user.status == USED
    assert profile.status == EMPTY
    assert not profile.delete
    assert bucket.status == UNKNOWN


def test_bucket_findings() -> None:
    pab = {"BlockPublicAcls": True, "IgnorePublicAcls": False}
    policy = {"Statement": {"Effect": "Allow", "Principal": {"AWS": "*"}}}
    findings = bucket_findings({"public_access_block": pab, "policy": policy})
    assert findings[0].startswith("public access block not fully on: IgnorePublicAcls")
    assert "bucket policy allows any principal with no condition" in findings
    guarded = {"Statement": [{"Effect": "Allow", "Principal": "*", "Condition": {"x": 1}}]}
    assert "bucket policy allows any principal with no condition" not in bucket_findings(
        {"policy": guarded}
    )
