"""Read S3 buckets of every region, with the settings that Terraform keeps as separate
resources: bucket policy, versioning, default encryption, lifecycle rules, public access block."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from botocore.exceptions import ClientError

from aws_tf_import.discover_iam import iso, tags
from aws_tf_import.models import BUCKET, Resource

log = logging.getLogger(__name__)

# The error codes S3 gives when a bucket simply has no such setting.
NOT_SET = {
    "NoSuchTagSet",
    "NoSuchBucketPolicy",
    "ServerSideEncryptionConfigurationNotFoundError",
    "NoSuchLifecycleConfiguration",
    "NoSuchPublicAccessBlockConfiguration",
}


def bucket_region(s3: Any, name: str) -> str:
    """GetBucketLocation returns no value for us-east-1 and the old name `EU` for eu-west-1."""
    location = s3.get_bucket_location(Bucket=name).get("LocationConstraint")
    if not location:
        return "us-east-1"
    if location == "EU":
        return "eu-west-1"
    return location


def plain(value: Any) -> Any:
    """Turn the datetimes inside an API answer into ISO text, so the inventory is plain JSON."""
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%dT%H:%M:%SZ")
    return value


class _Reader:
    def __init__(self, client: Any, bucket: str) -> None:
        self.client = client
        self.bucket = bucket
        self.problems: list[str] = []

    def get(self, op: str) -> dict[str, Any] | None:
        try:
            return getattr(self.client, op)(Bucket=self.bucket)
        except ClientError as err:
            code = err.response.get("Error", {}).get("Code", "")
            if code not in NOT_SET:
                self.problems.append(f"{op} failed: {code or err}")
            return None


def discover_s3(
    client_for: Callable[[str], Any], keep: Callable[[str], bool], errors: list[str]
) -> list[Resource]:
    """`client_for(region)` returns an S3 client for that region. Each bucket is read with the
    client of its own region, which avoids redirects and errors on opt-in regions."""
    home = client_for("us-east-1")
    buckets: list[dict[str, Any]] = []
    for page in home.get_paginator("list_buckets").paginate():
        buckets.extend(page.get("Buckets", []))

    out = []
    for b in buckets:
        name = b["Name"]
        if not keep(name):
            continue
        try:
            region = bucket_region(home, name)
        except ClientError as err:
            errors.append(f"bucket {name}: cannot read its region, skipped: {err}")
            continue
        out.append(
            _read_bucket(client_for(region), name, region, iso(b.get("CreationDate")), errors)
        )
    return out


def _read_bucket(
    s3: Any, name: str, region: str, created: str | None, errors: list[str]
) -> Resource:
    read = _Reader(s3, name)

    tagging = read.get("get_bucket_tagging")
    policy = read.get("get_bucket_policy")
    versioning = read.get("get_bucket_versioning") or {}
    encryption = read.get("get_bucket_encryption")
    lifecycle = read.get("get_bucket_lifecycle_configuration")
    pab = read.get("get_public_access_block")

    has_objects: bool | None = None
    try:
        listing = s3.list_objects_v2(Bucket=name, MaxKeys=1)
        has_objects = listing.get("KeyCount", 0) > 0
    except ClientError as err:
        read.problems.append(f"cannot list objects: {err}")

    errors.extend(f"bucket {name}: {p}" for p in read.problems)
    return Resource(
        kind=BUCKET,
        name=name,
        arn=f"arn:aws:s3:::{name}",
        data={
            "region": region,
            "created": created,
            "tags": tags((tagging or {}).get("TagSet")),
            "policy": json.loads(policy["Policy"]) if policy else None,
            "versioning": versioning.get("Status"),
            "mfa_delete": versioning.get("MFADelete"),
            "encryption_rules": (
                (encryption or {}).get("ServerSideEncryptionConfiguration", {}).get("Rules", [])
            ),
            "lifecycle_rules": plain((lifecycle or {}).get("Rules", [])),
            "public_access_block": (pab or {}).get("PublicAccessBlockConfiguration"),
            "has_objects": has_objects,
        },
        errors=read.problems,
    )
