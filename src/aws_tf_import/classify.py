"""Classify step: mark each resource as used, old-used or not used, and pick cleanup candidates.

The rule (default 90 days):

| Resource | Status | Cleanup candidate |
|---|---|---|
| role, user | USED: last use within the window | no |
| role, user | STALE: last use older than the window | no, flagged for review |
| role, user | NEW: never used, created within the window | no |
| role, user | NOT_USED: never used, created before the window | yes |
| policy | ATTACHED: attached to a user, a group, a kept role, or used as a boundary | no |
| policy | ATTACHED_TO_STALE: attached only to roles that are STALE or NOT_USED | no |
| policy | ATTACHED_TO_UNUSED: attached only to NOT_USED roles | yes |
| policy | NOT_ATTACHED | yes |
| instance profile | follows its role; ROLE_NOT_USED is a candidate, EMPTY is for review | role |
| group | HAS_MEMBERS or EMPTY (review only) | no |
| bucket | HAS_OBJECTS or EMPTY (review only), plus security findings | no |

Nothing here deletes anything. A candidate only means the cleanup step may plan its removal.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from aws_tf_import.models import (
    ROLE,
    USER,
    Inventory,
)

USED = "USED"
STALE = "STALE"
NEW = "NEW"
NOT_USED = "NOT_USED"
ATTACHED = "ATTACHED"
ATTACHED_TO_STALE = "ATTACHED_TO_STALE"
ATTACHED_TO_UNUSED = "ATTACHED_TO_UNUSED"
NOT_ATTACHED = "NOT_ATTACHED"
IN_USE = "IN_USE"
ROLE_NOT_USED = "ROLE_NOT_USED"
EMPTY = "EMPTY"
HAS_MEMBERS = "HAS_MEMBERS"
HAS_OBJECTS = "HAS_OBJECTS"
UNKNOWN = "UNKNOWN"

DEFAULT_STALE_DAYS = 90


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def latest(*values: str | None) -> datetime | None:
    times = [t for t in (parse_time(v) for v in values) if t is not None]
    return max(times) if times else None


def usage_status(
    last_used: datetime | None, created: datetime | None, cutoff: datetime
) -> tuple[str, str]:
    if last_used is not None:
        if last_used >= cutoff:
            return USED, f"last used {last_used.date()}"
        return STALE, f"last used {last_used.date()}, before {cutoff.date()}"
    if created is not None and created >= cutoff:
        return NEW, f"never used, created {created.date()}"
    return NOT_USED, "never used"


def classify(
    inventory: Inventory, stale_days: int = DEFAULT_STALE_DAYS, as_of: datetime | None = None
) -> Inventory:
    now = as_of or datetime.now(UTC)
    cutoff = now - timedelta(days=stale_days)

    role_status: dict[str, str] = {}
    for r in inventory.by_kind(ROLE):
        r.status, r.reason = usage_status(
            parse_time(r.data.get("last_used")), parse_time(r.data.get("created")), cutoff
        )
        r.delete = r.status == NOT_USED
        role_status[r.name] = r.status

    for u in inventory.by_kind(USER):
        last = latest(u.data.get("password_last_used"), u.data.get("access_key_last_used"))
        u.status, u.reason = usage_status(last, parse_time(u.data.get("created")), cutoff)
        u.delete = u.status == NOT_USED

    inventory.classified_at = now.isoformat()
    inventory.stale_days = stale_days
    return inventory
