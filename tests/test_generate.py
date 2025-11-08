import json
from pathlib import Path

from aws_tf_import.generate import MANIFEST, Generator, generate, label_base
from aws_tf_import.models import Inventory, Resource


def test_labels_are_valid_and_unique() -> None:
    assert label_base("My-Role.v2") == "my_role_v2"
    assert label_base("123abc") == "r_123abc"
    assert label_base("---") == "resource"
    inv = Inventory("1", "now")
    gen = Generator(inv, "us-east-1")
    assert [gen.label("t", "a"), gen.label("t", "a"), gen.label("t", "a")] == ["a", "a_2", "a_3"]


def _role(name: str, **data: object) -> Resource:
    base = {"assume_role_policy": {"Version": "2012-10-17", "Statement": []}}
    return Resource("role", name, f"arn:aws:iam::1:role/{name}", {**base, **data})


def test_skip_set_and_literal_fallback(tmp_path: Path) -> None:
    profile = Resource("instance_profile", "web", "arn:ip", {"roles": ["web"], "path": "/"})
    inv = Inventory("1", "now", [_role("web"), profile])
    gen = generate(inv, tmp_path, "us-east-1", skip={"role:web"})
    text = (tmp_path / "iam_instance_profiles.tf").read_text()
    assert 'role = "web"' in text
    assert not (tmp_path / "iam_roles.tf").exists()
    assert [e.owner for e in gen.entries] == ["instance_profile:web"]


def test_skip_candidates(tmp_path: Path) -> None:
    unused = _role("unused")
    unused.delete = True
    gen = generate(Inventory("1", "now", [unused, _role("kept")]), tmp_path, "eu-west-1")
    assert len(gen.entries) == 2
    gen = Generator(Inventory("1", "now", [unused, _role("kept")]), "eu-west-1", None, True)
    gen.run()
    assert [e.owner for e in gen.entries] == ["role:kept"]


def test_manifest_lists_owners_and_policy_arns(tmp_path: Path) -> None:
    role = _role("app", attached_policies=["arn:aws:iam::aws:policy/X"])
    generate(Inventory("1", "now", [role]), tmp_path, "us-east-1")
    manifest = json.loads((tmp_path / MANIFEST).read_text())
    entries = {e["address"]: e for e in manifest["entries"]}
    assert entries["aws_iam_role_policy_attachment.app__x"]["policy_arn"].endswith("/X")
    assert entries["aws_iam_role.app"]["owner"] == "role:app"


def test_bucket_settings_edge_cases(tmp_path: Path) -> None:
    bucket = Resource(
        "bucket",
        "b",
        "arn:aws:s3:::b",
        {
            "region": "us-east-1",
            "versioning": "Suspended",
            "mfa_delete": "Disabled",
            "encryption_rules": [{"ApplyServerSideEncryptionByDefault": {}}],
            "lifecycle_rules": [
                {"ID": "legacy", "Status": "Enabled", "Prefix": "old/"},
                {
                    "Status": "Enabled",
                    "Filter": {"ObjectSizeLessThan": 10},
                    "Expiration": {"ExpiredObjectDeleteMarker": True},
                    "Transitions": [{"Date": "2025-01-16T00:00:00Z", "StorageClass": "GLACIER"}],
                    "NoncurrentVersionExpiration": {"NewerNoncurrentVersions": 3},
                },
                {"ID": "none", "Status": "Enabled"},
            ],
        },
    )
    generate(Inventory("1", "now", [bucket]), tmp_path, "us-east-1")
    text = (tmp_path / "s3_buckets.tf").read_text()
    assert 'mfa_delete = "Disabled"' in text
    assert 'sse_algorithm = "AES256"' in text
    assert 'prefix = "old/"' in text
    assert "object_size_less_than = 10" in text
    assert "expired_object_delete_marker = true" in text
    assert 'date          = "2025-01-16T00:00:00Z"' in text
    assert "newer_noncurrent_versions = 3" in text
    assert "filter {}" in text
    assert "provider" not in text
