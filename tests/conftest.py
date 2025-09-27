"""A fake AWS account in moto with hand-made IAM and S3 resources. No call leaves the machine."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import boto3
import pytest
from moto import mock_aws

TRUST_EC2 = {
    "Version": "2012-10-17",
    "Statement": [
        {
            "Effect": "Allow",
            "Principal": {"Service": "ec2.amazonaws.com"},
            "Action": "sts:AssumeRole",
        }
    ],
}
READ_LOGS = {
    "Version": "2012-10-17",
    "Statement": [
        {
            "Sid": "ReadLogs",
            "Effect": "Allow",
            "Action": ["s3:GetObject", "s3:ListBucket"],
            "Resource": ["arn:aws:s3:::app-logs", "arn:aws:s3:::app-logs/${aws:username}/*"],
        }
    ],
}


@pytest.fixture(autouse=True)
def _fake_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch) -> Iterator[boto3.Session]:
    # AWS managed policies exist in moto only when this is set.
    monkeypatch.setenv("MOTO_IAM_LOAD_MANAGED_POLICIES", "true")
    with mock_aws():
        session = boto3.Session(region_name="us-east-1")
        seed_iam(session.client("iam"))
        yield session


def seed_iam(iam: Any) -> None:
    trust = json.dumps(TRUST_EC2)
    iam.create_role(
        RoleName="app-server",
        AssumeRolePolicyDocument=trust,
        Description="App servers",
        MaxSessionDuration=7200,
        Tags=[{"Key": "team", "Value": "platform"}],
    )
    iam.create_role(RoleName="old-batch", AssumeRolePolicyDocument=trust, Path="/batch/")
    iam.create_role(
        RoleName="AWSServiceRoleForSupport",
        AssumeRolePolicyDocument=trust,
        Path="/aws-service-role/support.amazonaws.com/",
    )
    iam.put_role_policy(
        RoleName="app-server", PolicyName="inline-logs", PolicyDocument=json.dumps(READ_LOGS)
    )
    arn = iam.create_policy(
        PolicyName="read-logs", PolicyDocument=json.dumps(READ_LOGS), Description="Read logs"
    )["Policy"]["Arn"]
    iam.create_policy(PolicyName="unused-policy", PolicyDocument=json.dumps(READ_LOGS))
    iam.attach_role_policy(RoleName="app-server", PolicyArn=arn)
    iam.attach_role_policy(
        RoleName="app-server", PolicyArn="arn:aws:iam::aws:policy/ReadOnlyAccess"
    )
    iam.attach_role_policy(RoleName="old-batch", PolicyArn=arn)
    iam.create_instance_profile(InstanceProfileName="app-server")
    iam.add_role_to_instance_profile(InstanceProfileName="app-server", RoleName="app-server")

    iam.create_group(GroupName="developers")
    iam.create_group(GroupName="empty-group")
    iam.attach_group_policy(GroupName="developers", PolicyArn=arn)
    iam.create_user(UserName="alice", Tags=[{"Key": "team", "Value": "platform"}])
    iam.add_user_to_group(GroupName="developers", UserName="alice")
    iam.put_user_policy(
        UserName="alice", PolicyName="alice-extra", PolicyDocument=json.dumps(READ_LOGS)
    )
    iam.create_access_key(UserName="alice")
