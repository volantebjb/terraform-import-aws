"""Discover step: read IAM and S3 from one AWS account into an inventory file."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

import boto3
from botocore.config import Config

from aws_tf_import.discover_iam import NameFilter, discover_iam
from aws_tf_import.discover_s3 import discover_s3
from aws_tf_import.models import Inventory

log = logging.getLogger(__name__)

# Adaptive retries slow down on throttling instead of failing a run over 1,000 resources.
RETRY = Config(retries={"mode": "adaptive", "max_attempts": 10})

SERVICES = ("iam", "s3")


def discover(
    session: boto3.Session,
    services: tuple[str, ...] = SERVICES,
    include: str | None = None,
    exclude: str | None = None,
) -> Inventory:
    keep = NameFilter(include, exclude)
    errors: list[str] = []
    account = session.client("sts", config=RETRY).get_caller_identity()["Account"]
    inventory = Inventory(account_id=account, discovered_at=datetime.now(UTC).isoformat())

    if "iam" in services:
        log.info("reading IAM")
        inventory.resources += discover_iam(session.client("iam", config=RETRY), keep, errors)
    if "s3" in services:
        log.info("reading S3")
        clients: dict[str, Any] = {}

        def client_for(region: str) -> Any:
            if region not in clients:
                clients[region] = session.client("s3", region_name=region, config=RETRY)
            return clients[region]

        inventory.resources += discover_s3(client_for, keep, errors)

    inventory.errors = errors
    for err in errors:
        log.warning("%s", err)
    return inventory


def make_session(profile: str | None, region: str | None) -> boto3.Session:
    return boto3.Session(profile_name=profile, region_name=region)
