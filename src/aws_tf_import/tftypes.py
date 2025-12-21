"""The registry of Terraform types: every type the tool writes, in one place.

Each step reads this table instead of keeping its own list:

- `generate` refuses a type that is not here, or that belongs to another inventory kind.
- `compare` finds managed resources by the `name_attr` of the top-level types.
- `aws-tf-import types` prints the table, and a test checks that the README lists the same types.

To add a Terraform type: add a row here, then write it in `generate`.
"""

from __future__ import annotations

from dataclasses import dataclass

from aws_tf_import.models import BUCKET, GROUP, INSTANCE_PROFILE, POLICY, ROLE, USER


@dataclass(frozen=True)
class TfType:
    name: str
    kind: str
    """The inventory kind that owns it. A sub-resource is imported and removed with its owner."""
    import_id: str
    """The format of the `id` in its `import` block."""
    name_attr: str | None = None
    """Top-level types only: the attribute that holds the AWS name."""
    id_changes: bool = False
    """True when the import ID changes while the resource stays the same (a user's group list).
    Its label is then kept per owner, not per import ID."""

    @property
    def top_level(self) -> bool:
        return self.name_attr is not None


_ALL = (
    TfType("aws_iam_policy", POLICY, "policy ARN", "name"),
    TfType("aws_iam_group", GROUP, "group name", "name"),
    TfType("aws_iam_group_policy", GROUP, "group:policy"),
    TfType("aws_iam_group_policy_attachment", GROUP, "group/policy-ARN"),
    TfType("aws_iam_role", ROLE, "role name", "name"),
    TfType("aws_iam_role_policy", ROLE, "role:policy"),
    TfType("aws_iam_role_policy_attachment", ROLE, "role/policy-ARN"),
    TfType("aws_iam_user", USER, "user name", "name"),
    TfType("aws_iam_user_policy", USER, "user:policy"),
    TfType("aws_iam_user_policy_attachment", USER, "user/policy-ARN"),
    TfType("aws_iam_user_group_membership", USER, "user/group1/group2/...", id_changes=True),
    TfType("aws_iam_instance_profile", INSTANCE_PROFILE, "instance profile name", "name"),
    TfType("aws_s3_bucket", BUCKET, "bucket name", "bucket"),
    TfType("aws_s3_bucket_policy", BUCKET, "bucket name"),
    TfType("aws_s3_bucket_versioning", BUCKET, "bucket name"),
    TfType("aws_s3_bucket_server_side_encryption_configuration", BUCKET, "bucket name"),
    TfType("aws_s3_bucket_lifecycle_configuration", BUCKET, "bucket name"),
    TfType("aws_s3_bucket_public_access_block", BUCKET, "bucket name"),
)

TYPES: dict[str, TfType] = {t.name: t for t in _ALL}
TOP_LEVEL: dict[str, TfType] = {t.name: t for t in _ALL if t.top_level}


def get(name: str, kind: str) -> TfType:
    """Return the registered type, or fail if it is unknown or owned by another kind."""
    t = TYPES.get(name)
    if t is None:
        raise ValueError(f"{name} is not in the type registry (tftypes.py)")
    if t.kind != kind:
        raise ValueError(f"{name} belongs to kind {t.kind!r}, not {kind!r}")
    return t


def label_key(tf_type: str, owner: str, import_id: str) -> tuple[str, str]:
    """The key that keeps a resource's Terraform label stable from one run to the next."""
    t = TYPES.get(tf_type)
    return (tf_type, owner if t and t.id_changes else import_id)


def render_table() -> str:
    lines = ["| Terraform type | Owner | Import ID |", "|---|---|---|"]
    lines += [f"| `{t.name}` | {t.kind} | `{t.import_id}` |" for t in _ALL]
    return "\n".join(lines) + "\n"
