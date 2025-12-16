"""Cleanup step: plan the removal of not-used resources from the Terraform code.

It edits `.tf` files only. It never calls AWS. Two modes:

- `destroy`: delete the `resource` and `import` blocks. After the resources were imported, the
  next `terraform apply` deletes them in AWS.
- `forget`: delete the blocks and write `removed` blocks with `destroy = false`. Terraform stops
  managing the resources and leaves them in AWS.

Without `apply=True` it only returns the plan. With it, each changed file keeps a `.bak` copy.
A deleted role takes its inline policies, attachments and instance profiles with it. A deleted
policy takes every attachment of it.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aws_tf_import.generate import MANIFEST
from aws_tf_import.hcl import Block, Expr, render_block
from aws_tf_import.models import INSTANCE_PROFILE, POLICY, ROLE, Inventory

DESTROY = "destroy"
FORGET = "forget"
MODES = (DESTROY, FORGET)
REMOVED_FILE = "removed.tf"

_RESOURCE_HEAD = re.compile(r'resource\s+"([^"]+)"\s+"([^"]+)"\s*\{')
_IMPORT_HEAD = re.compile(r"import\s*\{")
_IMPORT_TO = re.compile(r"^\s*to\s*=\s*([A-Za-z0-9_.\-\[\]\"]+)\s*$", re.MULTILINE)


@dataclass
class TopBlock:
    start: int
    end: int
    kind: str
    address: str


@dataclass
class CleanupPlan:
    mode: str
    candidates: list[str] = field(default_factory=list)
    addresses: list[str] = field(default_factory=list)
    files: dict[str, list[str]] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def _skip_string(text: str, i: int) -> int:
    """`i` is just after an opening quote. Return the index just after the closing quote,
    stepping over escapes and `${ ... }` parts that can hold quotes of their own."""
    depth = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if depth == 0 and ch == '"':
            return i + 1
        if text.startswith("${", i) or text.startswith("%{", i):
            depth += 1
            i += 2
            continue
        if depth and ch == "}":
            depth -= 1
        elif depth and ch == '"':
            i = _skip_string(text, i + 1)
            continue
        i += 1
    return i


_HEREDOC = re.compile(r"<<-?([A-Za-z_][A-Za-z0-9_]*)[ \t]*\n")


def top_level_blocks(text: str) -> list[TopBlock]:
    """Find every top-level block with its span. Braces inside strings, comments and heredocs
    are skipped, so a policy that contains `{` does not end a block early."""
    blocks: list[TopBlock] = []
    i, depth, start = 0, 0, -1
    while i < len(text):
        ch = text[i]
        if ch == '"':
            i = _skip_string(text, i + 1)
            continue
        if ch == "#" or text.startswith("//", i):
            nl = text.find("\n", i)
            i = len(text) if nl == -1 else nl
            continue
        if text.startswith("/*", i):
            close = text.find("*/", i + 2)
            i = len(text) if close == -1 else close + 2
            continue
        heredoc = _HEREDOC.match(text, i)
        if heredoc:
            marker = re.compile(rf"^[ \t]*{heredoc.group(1)}[ \t]*$", re.MULTILINE)
            m = marker.search(text, heredoc.end())
            i = len(text) if m is None else m.end()
            continue
        if ch == "{":
            if depth == 0:
                start = text.rfind("\n", 0, i) + 1
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start >= 0:
                end = i + 1
                if end < len(text) and text[end] == "\n":
                    end += 1
                blocks.append(_describe(text, start, end))
                start = -1
        i += 1
    return blocks


def _describe(text: str, start: int, end: int) -> TopBlock:
    chunk = text[start:end]
    head = _RESOURCE_HEAD.match(chunk.lstrip())
    if head:
        return TopBlock(start, end, "resource", f"{head.group(1)}.{head.group(2)}")
    if _IMPORT_HEAD.match(chunk.lstrip()):
        to = _IMPORT_TO.search(chunk)
        return TopBlock(start, end, "import", to.group(1) if to else "")
    return TopBlock(start, end, "other", "")


def remove_blocks(text: str, addresses: set[str]) -> tuple[str, list[str]]:
    """Return the text without the resource and import blocks of `addresses`."""
    removed: list[str] = []
    out, last = [], 0
    for b in top_level_blocks(text):
        if b.kind in ("resource", "import") and b.address in addresses:
            out.append(text[last : b.start])
            last = b.end
            removed.append(f"{b.kind} {b.address}")
    out.append(text[last:])
    cleaned = re.sub(r"\n{3,}", "\n\n", "".join(out))
    return cleaned, removed


def addresses_to_remove(inventory: Inventory, manifest: dict[str, Any]) -> tuple[list[str], set]:
    candidates = {r.key for r in inventory.resources if r.delete}
    deleted_roles = {r.name for r in inventory.by_kind(ROLE) if r.delete}
    deleted_policies = {r.arn for r in inventory.by_kind(POLICY) if r.delete}
    # An instance profile whose role is removed cannot stay: its role reference would break.
    for ip in inventory.by_kind(INSTANCE_PROFILE):
        if any(role in deleted_roles for role in ip.data.get("roles", [])):
            candidates.add(ip.key)

    addresses: set[str] = set()
    for e in manifest.get("entries", []):
        if e["owner"] in candidates or e.get("policy_arn") in deleted_policies:
            addresses.add(e["address"])
    return sorted(candidates), addresses


def plan_cleanup(
    inventory: Inventory, tf_dir: Path, mode: str = DESTROY, apply: bool = False
) -> CleanupPlan:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}, not {mode!r}")
    manifest_path = tf_dir / MANIFEST
    if not manifest_path.exists():
        raise FileNotFoundError(f"{manifest_path} not found: run the generate step first")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    tf_account = manifest.get("account_id", "")
    if tf_account and inventory.account_id and tf_account != inventory.account_id:
        raise ValueError(
            f"the inventory is for account {inventory.account_id}, but {tf_dir} was generated "
            f"for account {tf_account}"
        )
    candidates, addresses = addresses_to_remove(inventory, manifest)
    plan = CleanupPlan(mode=mode, candidates=candidates, addresses=sorted(addresses))

    seen: set[str] = set()
    changed: dict[Path, str] = {}
    for path in sorted(tf_dir.glob("*.tf")):
        text = path.read_text(encoding="utf-8")
        new_text, removed = remove_blocks(text, addresses)
        if removed:
            plan.files[path.name] = removed
            changed[path] = new_text
            seen.update(r.split(" ", 1)[1] for r in removed if r.startswith("resource "))
    plan.missing = sorted(addresses - seen)

    if mode == FORGET and addresses - set(plan.missing):
        plan.files.setdefault(REMOVED_FILE, []).extend(
            f"removed {a}" for a in sorted(addresses - set(plan.missing))
        )
    if apply:
        _write(tf_dir, changed, sorted(addresses - set(plan.missing)), mode)
    return plan


def removed_block(address: str) -> str:
    lifecycle = Block("lifecycle").attr("destroy", False)
    return render_block(Block("removed").attr("from", Expr(address)).block(lifecycle))


def backup_path(path: Path) -> Path:
    """`x.tf.bak`, or `x.tf.1.bak`, `x.tf.2.bak`... An older backup is never overwritten."""
    candidate, n = path.with_name(path.name + ".bak"), 1
    while candidate.exists():
        candidate, n = path.with_name(f"{path.name}.{n}.bak"), n + 1
    return candidate


def _write(tf_dir: Path, changed: dict[Path, str], removed: list[str], mode: str) -> None:
    for path, text in changed.items():
        shutil.copyfile(path, backup_path(path))
        path.write_text(text, encoding="utf-8", newline="\n")
    if mode == FORGET and removed:
        target = tf_dir / REMOVED_FILE
        existing = target.read_text(encoding="utf-8") if target.exists() else ""
        blocks = "\n".join(removed_block(a) for a in removed)
        joined = existing.rstrip("\n") + "\n\n" + blocks if existing else blocks
        target.write_text(joined, encoding="utf-8", newline="\n")


def render_markdown(plan: CleanupPlan, applied: bool) -> str:
    state = "written" if applied else "preview only, nothing written (use --apply)"
    lines = [
        f"# Cleanup plan ({plan.mode}): {state}",
        "",
        f"- Candidates: {len(plan.candidates)}",
        f"- Terraform addresses: {len(plan.addresses)}",
        "",
    ]
    for file, items in sorted(plan.files.items()):
        lines += [f"## {file}", ""] + [f"- `{i}`" for i in items] + [""]
    if plan.missing:
        lines += ["## Not found in the files (already removed?)", ""]
        lines += [f"- `{a}`" for a in plan.missing] + [""]
    return "\n".join(lines)
