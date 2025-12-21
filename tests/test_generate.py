import json
from pathlib import Path

import pytest

from aws_tf_import.generate import MANIFEST, Generator, generate, label_base
from aws_tf_import.models import Inventory, Resource

ROOT = Path(__file__).parent.parent
EXAMPLE = ROOT / "examples"


def test_output_matches_the_committed_example(tmp_path: Path) -> None:
    """The example folder is what scripts/check-terraform.sh checks with fmt and validate. If this
    test fails after a wanted change, write the example again (see the README)."""
    inv = Inventory.load(EXAMPLE / "classified.json")
    generate(inv, tmp_path, "us-east-1")
    expected = sorted(p.name for p in (EXAMPLE / "terraform").iterdir() if p.is_file())
    assert sorted(p.name for p in tmp_path.iterdir()) == expected
    for name in expected:
        want = (EXAMPLE / "terraform" / name).read_text(encoding="utf-8")
        assert (tmp_path / name).read_text(encoding="utf-8") == want, name


def test_example_has_references_aliases_and_no_aws_tags() -> None:
    tf = EXAMPLE / "terraform"
    roles = (tf / "iam_roles.tf").read_text()
    assert "role       = aws_iam_role.app_server.name" in roles
    assert "policy_arn = aws_iam_policy.read_logs.arn" in roles
    assert '"arn:aws:iam::aws:policy/ReadOnlyAccess"' in roles
    assert "aws:cloudformation" not in roles
    assert "$${aws:username}" in roles
    buckets = (tf / "s3_buckets.tf").read_text()
    assert "provider = aws.eu_west_1" in buckets
    assert "object_size_greater_than = 1024" in buckets
    imports = (tf / "imports.tf").read_text()
    assert 'id = "app-server/arn:aws:iam::aws:policy/ReadOnlyAccess"' in imports
    assert 'id = "alice/developers"' in imports
    assert 'id = "app-server:inline-logs"' in imports
    assert 'alias  = "eu_west_1"' in (tf / "providers.tf").read_text()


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


def _bare_role(name: str) -> Resource:
    trust = {"Version": "2012-10-17", "Statement": []}
    return Resource("role", name, f"arn:aws:iam::1:role/{name}", {"assume_role_policy": trust})


def test_labels_stay_stable_when_run_again(tmp_path: Path) -> None:
    generate(Inventory("1", "now", [_bare_role("app_role")]), tmp_path, "us-east-1")
    # A new role with a colliding label sorts first. Without the manifest it would take
    # `app_role` and move the old role to `app_role_2`.
    inv = Inventory("1", "now", [_bare_role("app-role"), _bare_role("app_role")])
    gen = generate(inv, tmp_path, "us-east-1")
    labels = {e.import_id: e.address for e in gen.entries}
    assert labels == {"app_role": "aws_iam_role.app_role", "app-role": "aws_iam_role.app_role_2"}


def test_labels_of_gone_resources_are_not_reused(tmp_path: Path) -> None:
    generate(Inventory("1", "now", [_bare_role("old")]), tmp_path, "us-east-1")
    gen = generate(Inventory("1", "now", [_bare_role("Old")]), tmp_path, "us-east-1")
    assert [e.address for e in gen.entries] == ["aws_iam_role.old_2"]


def test_group_membership_label_survives_a_new_group(tmp_path: Path) -> None:
    def user(groups: list[str]) -> Resource:
        return Resource("user", "bob", "arn:u", {"groups": groups})

    first = generate(Inventory("1", "now", [user(["a"])]), tmp_path, "us-east-1")
    second = generate(Inventory("1", "now", [user(["a", "b"])]), tmp_path, "us-east-1")
    assert [e.address for e in first.entries] == [e.address for e in second.entries]
    assert second.entries[-1].import_id == "bob/a/b"


def test_old_files_are_removed_and_other_files_kept(tmp_path: Path) -> None:
    bucket = Resource("bucket", "b", "arn:aws:s3:::b", {"region": "us-east-1"})
    generate(Inventory("1", "now", [bucket]), tmp_path, "us-east-1")
    (tmp_path / "removed.tf").write_text("# written by cleanup\n")
    generate(Inventory("1", "now", [_bare_role("r")]), tmp_path, "us-east-1")
    assert not (tmp_path / "s3_buckets.tf").exists()
    assert (tmp_path / "iam_roles.tf").exists()
    assert (tmp_path / "removed.tf").exists()


def test_refuses_a_folder_of_another_account(tmp_path: Path) -> None:
    generate(Inventory("1", "now", [_bare_role("r")]), tmp_path, "us-east-1")
    with pytest.raises(ValueError, match="account 1, not 2"):
        generate(Inventory("2", "now", [_bare_role("r")]), tmp_path, "us-east-1")
