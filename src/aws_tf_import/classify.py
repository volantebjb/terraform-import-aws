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

from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from aws_tf_import.models import (
    BUCKET,
    GROUP,
    INSTANCE_PROFILE,
    POLICY,
    ROLE,
    USER,
    Inventory,
    Resource,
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


# IAM keeps the last use of a role for 400 days only. A role with no date was not used in that
# time; it may have been used before.
ROLE_NEVER = "no use in the last 400 days (IAM keeps role use for 400 days)"


def usage_status(
    last_used: datetime | None,
    created: datetime | None,
    cutoff: datetime,
    never: str = "never used",
) -> tuple[str, str]:
    if last_used is not None:
        if last_used >= cutoff:
            return USED, f"last used {last_used.date()}"
        return STALE, f"last used {last_used.date()}, before {cutoff.date()}"
    if created is not None and created >= cutoff:
        return NEW, f"{never}, created {created.date()}"
    return NOT_USED, never


def _unknown_usage(r: Resource) -> bool:
    """A role or user whose reads failed has no reliable "last used" date."""
    if not r.errors:
        return False
    r.status, r.reason = UNKNOWN, "read errors in discover: " + "; ".join(r.errors)
    return True


def classify(
    inventory: Inventory, stale_days: int = DEFAULT_STALE_DAYS, as_of: datetime | None = None
) -> Inventory:
    now = as_of or datetime.now(UTC)
    cutoff = now - timedelta(days=stale_days)

    role_status: dict[str, str] = {}
    for r in inventory.by_kind(ROLE):
        if not _unknown_usage(r):
            r.status, r.reason = usage_status(
                parse_time(r.data.get("last_used")),
                parse_time(r.data.get("created")),
                cutoff,
                ROLE_NEVER,
            )
        r.delete = r.status == NOT_USED
        role_status[r.name] = r.status

    for u in inventory.by_kind(USER):
        if not _unknown_usage(u):
            last = latest(u.data.get("password_last_used"), u.data.get("access_key_last_used"))
            u.status, u.reason = usage_status(last, parse_time(u.data.get("created")), cutoff)
        u.delete = u.status == NOT_USED

    for p in inventory.by_kind(POLICY):
        _classify_policy(p, role_status)

    for ip in inventory.by_kind(INSTANCE_PROFILE):
        _classify_instance_profile(ip, role_status)

    _classify_groups(inventory)

    for b in inventory.by_kind(BUCKET):
        _classify_bucket(b)

    # Safety rule: a resource that was not read in full is never a cleanup candidate.
    for r in inventory.resources:
        if r.errors and r.delete:
            r.delete = False
            r.reason += "; kept: read errors in discover"

    inventory.classified_at = now.isoformat()
    inventory.stale_days = stale_days
    return inventory


def _classify_groups(inventory: Inventory) -> None:
    members = Counter(g for u in inventory.by_kind(USER) for g in u.data.get("groups", []))
    for g in inventory.by_kind(GROUP):
        count = members[g.name]
        g.status = HAS_MEMBERS if count else EMPTY
        g.reason = f"{count} member(s)" if count else "no members, review by hand"
        g.delete = False


def _classify_policy(p: Resource, role_status: dict[str, str]) -> None:
    roles = p.data.get("attached_roles", [])
    users = p.data.get("attached_users", [])
    groups = p.data.get("attached_groups", [])
    p.delete = False
    if p.data.get("boundary_usage_count", 0):
        p.status, p.reason = ATTACHED, "used as a permissions boundary"
    elif users or groups:
        p.status, p.reason = ATTACHED, f"attached to {len(users)} user(s), {len(groups)} group(s)"
    elif not roles:
        p.status, p.reason, p.delete = NOT_ATTACHED, "not attached to anything", True
    else:
        # A role missing from the inventory (service-linked, filtered out) counts as in use.
        statuses = {role_status.get(name, USED) for name in roles}
        if statuses == {NOT_USED}:
            p.status, p.delete = ATTACHED_TO_UNUSED, True
            p.reason = f"attached only to {len(roles)} not used role(s)"
        elif statuses <= {STALE, NOT_USED}:
            # Kept: deleting it would take permissions from a STALE role that we keep.
            p.status = ATTACHED_TO_STALE
            p.reason = f"attached only to {len(roles)} stale or not used role(s)"
        else:
            p.status, p.reason = ATTACHED, f"attached to {len(roles)} role(s) in use"


def _classify_instance_profile(ip: Resource, role_status: dict[str, str]) -> None:
    roles = ip.data.get("roles", [])
    ip.delete = False
    if not roles:
        ip.status, ip.reason = EMPTY, "no role, review by hand"
    elif all(role_status.get(r) == NOT_USED for r in roles):
        ip.status, ip.reason, ip.delete = ROLE_NOT_USED, "its role is not used", True
    else:
        ip.status, ip.reason = IN_USE, "its role is kept"


def bucket_findings(data: dict) -> list[str]:
    findings = []
    pab = data.get("public_access_block")
    if not pab:
        findings.append("no public access block")
    elif not all(pab.get(k) for k in _PAB_KEYS):
        off = [k for k in _PAB_KEYS if not pab.get(k)]
        findings.append("public access block not fully on: " + ", ".join(off))
    if not data.get("encryption_rules"):
        findings.append("no default encryption")
    if data.get("versioning") != "Enabled":
        findings.append("versioning is not enabled")
    if not data.get("lifecycle_rules"):
        findings.append("no lifecycle rules")
    if _public_policy(data.get("policy")):
        findings.append("bucket policy allows any principal with no condition")
    return findings


_PAB_KEYS = ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")


def _public_policy(policy: dict | None) -> bool:
    if not policy:
        return False
    statements = policy.get("Statement", [])
    if isinstance(statements, dict):
        statements = [statements]
    for s in statements:
        if (
            s.get("Effect") == "Allow"
            and _any_principal(s.get("Principal"))
            and not s.get("Condition")
        ):
            return True
    return False


def _any_principal(principal: Any) -> bool:
    """`"*"`, `{"AWS": "*"}` and `{"AWS": ["*", ...]}` all mean anyone."""
    if principal == "*":
        return True
    if not isinstance(principal, dict):
        return False
    aws = principal.get("AWS")
    return aws == "*" or (isinstance(aws, list) and "*" in aws)


def _classify_bucket(b: Resource) -> None:
    has_objects = b.data.get("has_objects")
    b.delete = False
    if has_objects is None:
        b.status, b.reason = UNKNOWN, "could not list objects"
    elif has_objects:
        b.status, b.reason = HAS_OBJECTS, "has objects"
    else:
        b.status, b.reason = EMPTY, "empty, review by hand"
    b.findings = bucket_findings(b.data)
