"""Compare step: which discovered resources are already in Terraform, and which are not.

Terraform code is read in two ways, and both can be given:

- `.tf` files: `resource` blocks with a literal name, and `import` blocks.
- state files (`terraform.tfstate`, or the output of `terraform state pull`): every managed
  resource, also the ones inside modules or with a name set from a variable.

A top-level resource counts as managed when Terraform has it; its sub-resources (inline
policies, attachments, bucket settings) follow it.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import hcl2
from lark.exceptions import LarkError

from aws_tf_import.models import (
    BUCKET,
    GROUP,
    INSTANCE_PROFILE,
    POLICY,
    ROLE,
    USER,
    Inventory,
)

log = logging.getLogger(__name__)

# Terraform type -> (inventory kind, attribute that holds the AWS name)
IDENTITY = {
    "aws_iam_role": (ROLE, "name"),
    "aws_iam_policy": (POLICY, "name"),
    "aws_iam_user": (USER, "name"),
    "aws_iam_group": (GROUP, "name"),
    "aws_iam_instance_profile": (INSTANCE_PROFILE, "name"),
    "aws_s3_bucket": (BUCKET, "bucket"),
}


@dataclass
class Found:
    key: str
    address: str
    source: str


@dataclass
class CompareResult:
    managed: list[Found] = field(default_factory=list)
    unmanaged: list[str] = field(default_factory=list)
    terraform_only: list[Found] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)

    @property
    def managed_keys(self) -> set[str]:
        return {f.key for f in self.managed}

    def to_dict(self) -> dict[str, Any]:
        return {
            "managed": [f.__dict__ for f in self.managed],
            "unmanaged": self.unmanaged,
            "terraform_only": [f.__dict__ for f in self.terraform_only],
            "unreadable": self.unreadable,
        }


def _literal(value: Any) -> str | None:
    """python-hcl2 wraps expressions in `${...}`. Only a plain string names one resource."""
    if isinstance(value, str) and "${" not in value:
        return value
    return None


def _key(tf_type: str, name: str) -> str:
    kind, _ = IDENTITY[tf_type]
    if kind == POLICY and name.startswith("arn:"):
        name = name.rsplit("/", 1)[-1]
    return f"{kind}:{name}"


def read_tf_dir(directory: Path, unreadable: list[str]) -> list[Found]:
    found: list[Found] = []
    for path in sorted(directory.rglob("*.tf")):
        if ".terraform" in path.parts:
            continue
        try:
            with path.open(encoding="utf-8") as fh:
                doc = hcl2.load(fh)
        except (LarkError, ValueError) as err:
            unreadable.append(f"{path}: {err}")
            continue
        source = str(path)
        for entry in doc.get("resource", []):
            for tf_type, named in entry.items():
                if tf_type not in IDENTITY:
                    continue
                for label, body in named.items():
                    name = _literal(body.get(IDENTITY[tf_type][1]))
                    if name:
                        found.append(Found(_key(tf_type, name), f"{tf_type}.{label}", source))
        for block in doc.get("import", []):
            to = str(block.get("to", "")).removeprefix("${").removesuffix("}")
            tf_type = to.split(".")[-2] if to.count(".") >= 1 else ""
            name = _literal(block.get("id"))
            if tf_type in IDENTITY and name:
                found.append(Found(_key(tf_type, name), to, source))
    return found


def read_state(path: Path, unreadable: list[str] | None = None) -> list[Found]:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        if unreadable is None:
            raise
        unreadable.append(f"{path}: {err}")
        return []
    found: list[Found] = []
    for res in state.get("resources", []):
        tf_type = res.get("type")
        if res.get("mode") != "managed" or tf_type not in IDENTITY:
            continue
        prefix = f"{res['module']}." if res.get("module") else ""
        for inst in res.get("instances", []):
            name = inst.get("attributes", {}).get(IDENTITY[tf_type][1])
            if name:
                index = inst.get("index_key")
                suffix = f"[{json.dumps(index)}]" if index is not None else ""
                address = f"{prefix}{tf_type}.{res['name']}{suffix}"
                found.append(Found(_key(tf_type, name), address, str(path)))
    return found


def compare(
    inventory: Inventory, tf_dirs: list[Path] | None = None, states: list[Path] | None = None
) -> CompareResult:
    result = CompareResult()
    found: list[Found] = []
    for directory in tf_dirs or []:
        found += read_tf_dir(directory, result.unreadable)
    for state in states or []:
        found += read_state(state, result.unreadable)

    by_key: dict[str, Found] = {}
    for f in found:
        by_key.setdefault(f.key, f)
    known = {r.key for r in inventory.resources}

    for r in inventory.resources:
        if r.key in by_key:
            result.managed.append(by_key[r.key])
        else:
            result.unmanaged.append(r.key)
    result.terraform_only = [f for f in by_key.values() if f.key not in known]
    for line in result.unreadable:
        log.warning("cannot parse %s", line)
    return result


def render_markdown(result: CompareResult) -> str:
    lines = [
        "# Compare: AWS inventory and Terraform",
        "",
        "| What | Count |",
        "|---|---|",
        f"| Already in Terraform | {len(result.managed)} |",
        f"| Not in Terraform (to import) | {len(result.unmanaged)} |",
        f"| In Terraform, not found in AWS | {len(result.terraform_only)} |",
        f"| Files that could not be parsed | {len(result.unreadable)} |",
        "",
    ]
    if result.unmanaged:
        lines += ["## Not in Terraform", ""] + [f"- `{k}`" for k in result.unmanaged] + [""]
    if result.terraform_only:
        lines += ["## In Terraform, not found in AWS", ""]
        lines += [f"- `{f.key}` as `{f.address}` ({f.source})" for f in result.terraform_only]
        lines.append("")
    if result.managed:
        lines += ["## Already in Terraform", ""]
        lines += [f"- `{f.key}` as `{f.address}`" for f in result.managed]
        lines.append("")
    return "\n".join(lines)
