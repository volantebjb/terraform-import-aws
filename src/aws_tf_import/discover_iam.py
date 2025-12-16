"""Read hand-made IAM resources: roles, customer managed policies, users, groups, instance
profiles. Resources that AWS owns are skipped: service-linked roles and AWS managed policies."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from datetime import datetime
from typing import Any
from urllib.parse import unquote

from botocore.exceptions import ClientError

from aws_tf_import.models import GROUP, INSTANCE_PROFILE, POLICY, ROLE, USER, Resource

log = logging.getLogger(__name__)

SERVICE_LINKED_PATH = "/aws-service-role/"


def iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def policy_doc(raw: Any) -> dict[str, Any]:
    """IAM returns policy documents URL-encoded. boto3 decodes most of them, not all."""
    if isinstance(raw, dict):
        return raw
    return json.loads(unquote(raw))


def tags(raw: list[dict[str, str]] | None) -> dict[str, str]:
    return {t["Key"]: t["Value"] for t in raw or []}


def inline(raw: list[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    return {p["PolicyName"]: policy_doc(p["PolicyDocument"]) for p in raw or []}


def attached(raw: list[dict[str, str]] | None) -> list[str]:
    return sorted(p["PolicyArn"] for p in raw or [])


def boundary(raw: dict[str, str] | None) -> str | None:
    return (raw or {}).get("PermissionsBoundaryArn")


class NameFilter:
    def __init__(self, include: str | None = None, exclude: str | None = None) -> None:
        self._include = re.compile(include) if include else None
        self._exclude = re.compile(exclude) if exclude else None

    def __call__(self, name: str) -> bool:
        if self._include and not self._include.search(name):
            return False
        return not (self._exclude and self._exclude.search(name))


def _collect(client: Any, op: str, keys: list[str], **kwargs: Any) -> dict[str, list[Any]]:
    out: dict[str, list[Any]] = {k: [] for k in keys}
    for page in client.get_paginator(op).paginate(**kwargs):
        for k in keys:
            out[k].extend(page.get(k, []))
    return out


def _list(client: Any, op: str, key: str, **kwargs: Any) -> list[Any]:
    return _collect(client, op, [key], **kwargs)[key]


def discover_iam(iam: Any, keep: Callable[[str], bool], errors: list[str]) -> list[Resource]:
    """One `GetAccountAuthorizationDetails` pass gives roles, users, groups and policies with
    their inline policies and attachments: a few calls for 1,000 resources instead of thousands.
    A few fields it does not return are read with list calls."""
    details = _collect(
        iam,
        "get_account_authorization_details",
        ["RoleDetailList", "UserDetailList", "GroupDetailList", "Policies"],
        Filter=["Role", "User", "Group", "LocalManagedPolicy"],
    )
    role_extra = {r["RoleName"]: r for r in _list(iam, "list_roles", "Roles")}
    user_extra = {u["UserName"]: u for u in _list(iam, "list_users", "Users")}

    resources: list[Resource] = []
    roles = _roles(details["RoleDetailList"], role_extra, keep)
    resources += roles
    resources += _users(iam, details["UserDetailList"], user_extra, keep, errors)
    resources += _groups(details["GroupDetailList"], keep)
    resources += _policies(iam, details["Policies"], details, keep, errors)
    kept_roles = {r.name for r in roles}
    resources += _instance_profiles(iam, kept_roles, keep)
    return resources


def _roles(
    detail: list[dict[str, Any]], extra: dict[str, dict[str, Any]], keep: Callable[[str], bool]
) -> list[Resource]:
    out = []
    for r in detail:
        name = r["RoleName"]
        if r["Path"].startswith(SERVICE_LINKED_PATH):
            log.debug("skip service-linked role %s", name)
            continue
        if not keep(name):
            continue
        more = extra.get(name, {})
        last = r.get("RoleLastUsed") or {}
        out.append(
            Resource(
                kind=ROLE,
                name=name,
                arn=r["Arn"],
                data={
                    "path": r["Path"],
                    "description": more.get("Description", ""),
                    "max_session_duration": more.get("MaxSessionDuration", 3600),
                    "assume_role_policy": policy_doc(r["AssumeRolePolicyDocument"]),
                    "permissions_boundary": boundary(r.get("PermissionsBoundary")),
                    "tags": tags(r.get("Tags")),
                    "created": iso(r.get("CreateDate")),
                    "last_used": iso(last.get("LastUsedDate")),
                    "last_used_region": last.get("Region"),
                    "inline_policies": inline(r.get("RolePolicyList")),
                    "attached_policies": attached(r.get("AttachedManagedPolicies")),
                },
            )
        )
    return out


def _access_key_last_used(iam: Any, user: str) -> tuple[str | None, str | None]:
    """Return (latest use, error). On an error the date is not known, which is not the same
    as "never used": the caller must not treat the user as unused."""
    latest: str | None = None
    try:
        keys = _list(iam, "list_access_keys", "AccessKeyMetadata", UserName=user)
        for key in keys:
            got = iam.get_access_key_last_used(AccessKeyId=key["AccessKeyId"])
            used = iso(got.get("AccessKeyLastUsed", {}).get("LastUsedDate"))
            if used and (latest is None or used > latest):
                latest = used
    except ClientError as err:
        return None, f"cannot read access keys: {err}"
    return latest, None


def _note(resource: Resource, problem: str | None, errors: list[str]) -> Resource:
    if problem:
        resource.errors.append(problem)
        errors.append(f"{resource.kind} {resource.name}: {problem}")
    return resource


def _users(
    iam: Any,
    detail: list[dict[str, Any]],
    extra: dict[str, dict[str, Any]],
    keep: Callable[[str], bool],
    errors: list[str],
) -> list[Resource]:
    out = []
    for u in detail:
        name = u["UserName"]
        if not keep(name):
            continue
        key_used, problem = _access_key_last_used(iam, name)
        user = Resource(
            kind=USER,
            name=name,
            arn=u["Arn"],
            data={
                "path": u["Path"],
                "permissions_boundary": boundary(u.get("PermissionsBoundary")),
                "tags": tags(u.get("Tags")),
                "created": iso(u.get("CreateDate")),
                "password_last_used": iso(extra.get(name, {}).get("PasswordLastUsed")),
                "access_key_last_used": key_used,
                "groups": sorted(u.get("GroupList", [])),
                "inline_policies": inline(u.get("UserPolicyList")),
                "attached_policies": attached(u.get("AttachedManagedPolicies")),
            },
        )
        out.append(_note(user, problem, errors))
    return out


def _groups(detail: list[dict[str, Any]], keep: Callable[[str], bool]) -> list[Resource]:
    return [
        Resource(
            kind=GROUP,
            name=g["GroupName"],
            arn=g["Arn"],
            data={
                "path": g["Path"],
                "created": iso(g.get("CreateDate")),
                "inline_policies": inline(g.get("GroupPolicyList")),
                "attached_policies": attached(g.get("AttachedManagedPolicies")),
            },
        )
        for g in detail
        if keep(g["GroupName"])
    ]


def _policies(
    iam: Any,
    detail: list[dict[str, Any]],
    all_details: dict[str, list[Any]],
    keep: Callable[[str], bool],
    errors: list[str],
) -> list[Resource]:
    users_of: dict[str, list[str]] = {}
    for kind, items, name_key in (
        ("roles", all_details["RoleDetailList"], "RoleName"),
        ("users", all_details["UserDetailList"], "UserName"),
        ("groups", all_details["GroupDetailList"], "GroupName"),
    ):
        for item in items:
            for arn in attached(item.get("AttachedManagedPolicies")):
                users_of.setdefault(f"{kind}:{arn}", []).append(item[name_key])

    out = []
    for p in detail:
        arn = p["Arn"]
        # Some API answers (and moto) leave out PolicyName; the ARN always ends with it.
        name = p.get("PolicyName") or arn.rsplit("/", 1)[-1]
        if not keep(name):
            continue
        default = next(
            (v for v in p.get("PolicyVersionList", []) if v.get("IsDefaultVersion")), None
        )
        if default is None:
            errors.append(f"policy {name}: no default version in the API answer, skipped")
            continue
        problem = None
        try:
            policy_tags = tags(iam.list_policy_tags(PolicyArn=arn).get("Tags"))
        except ClientError as err:
            problem = f"cannot read tags: {err}"
            policy_tags = {}
        policy = Resource(
            kind=POLICY,
            name=name,
            arn=arn,
            data={
                "path": p["Path"],
                "description": p.get("Description", ""),
                "document": policy_doc(default["Document"]),
                "tags": policy_tags,
                "created": iso(p.get("CreateDate")),
                "boundary_usage_count": p.get("PermissionsBoundaryUsageCount", 0),
                "attached_roles": sorted(users_of.get(f"roles:{arn}", [])),
                "attached_users": sorted(users_of.get(f"users:{arn}", [])),
                "attached_groups": sorted(users_of.get(f"groups:{arn}", [])),
            },
        )
        out.append(_note(policy, problem, errors))
    return out


def _instance_profiles(
    iam: Any, kept_roles: set[str], keep: Callable[[str], bool]
) -> list[Resource]:
    out = []
    for p in _list(iam, "list_instance_profiles", "InstanceProfiles"):
        name = p["InstanceProfileName"]
        roles = [r["RoleName"] for r in p.get("Roles", [])]
        if roles and not any(r in kept_roles for r in roles):
            # Its role is service-linked or filtered out: the profile goes with it.
            continue
        if not keep(name):
            continue
        out.append(
            Resource(
                kind=INSTANCE_PROFILE,
                name=name,
                arn=p["Arn"],
                data={
                    "path": p["Path"],
                    "roles": roles,
                    "created": iso(p.get("CreateDate")),
                },
            )
        )
    return out
