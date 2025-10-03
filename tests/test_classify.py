from datetime import UTC, datetime
from pathlib import Path

import pytest

from aws_tf_import.classify import (
    NEW,
    NOT_USED,
    STALE,
    USED,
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


def test_usage_status_edges() -> None:
    cutoff = datetime(2024, 9, 16, tzinfo=UTC)
    assert usage_status(None, None, cutoff)[0] == NOT_USED
    assert usage_status(cutoff, None, cutoff)[0] == USED


def test_users_use_the_latest_activity() -> None:
    user = Resource(
        "user",
        "u",
        data={
            "password_last_used": "2024-01-17T00:00:00Z",
            "access_key_last_used": "2024-12-25T00:00:00Z",
        },
    )
    classify(Inventory("1", "now", [user]), 90, AS_OF)
    assert user.status == USED
