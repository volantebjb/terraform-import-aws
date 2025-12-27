"""Verify step: prove that the import changes nothing in AWS.

It runs `terraform init` and `terraform plan` in the generated folder, reads the plan as JSON
(`terraform show -json`), and sorts every resource change:

| Plan says | Meaning | Result |
|---|---|---|
| import, no change | imported, and the code matches AWS | ok |
| no change, no import | already in the state | ok |
| forget | a `removed` block with `destroy = false` (cleanup forget mode) | ok |
| import with an update | imported, but the code differs from AWS | drift: fails |
| update without import | the code differs from what Terraform manages | drift: fails |
| create, replace | apply would create or replace a resource | blocker: fails |
| delete | apply would delete a resource | blocker, unless `allow_delete` |

`allow_delete` is for the plan after `cleanup --mode destroy`: then the deletes are expected, and
the report lists them for review. The plan can also be read from a file (`terraform show -json
plan > plan.json`), so the check runs in CI without AWS credentials.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aws_tf_import.generate import read_manifest

PLAN_FILE = "aws-tf-import.tfplan"

Runner = Callable[..., subprocess.CompletedProcess[str]]


@dataclass
class Change:
    address: str
    actions: list[str]
    importing: bool = False
    attributes: list[str] = field(default_factory=list)

    def describe(self) -> str:
        what = "+".join(self.actions)
        if self.importing:
            what = f"import, {what}"
        if self.attributes:
            what += ": " + ", ".join(self.attributes)
        return f"`{self.address}` ({what})"


@dataclass
class VerifyResult:
    imported: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    forgotten: list[str] = field(default_factory=list)
    deletes: list[Change] = field(default_factory=list)
    drift: list[Change] = field(default_factory=list)
    blockers: list[Change] = field(default_factory=list)
    not_in_plan: list[str] = field(default_factory=list)
    allow_delete: bool = False

    @property
    def ok(self) -> bool:
        return not self.drift and not self.blockers and (self.allow_delete or not self.deletes)


def changed_attributes(change: dict[str, Any]) -> list[str]:
    """Top-level attributes whose value differs between `before` and `after`, or that are
    only known after apply."""
    before = change.get("before") or {}
    after = change.get("after") or {}
    unknown = change.get("after_unknown") or {}
    keys = set(before) | set(after) | set(unknown)
    return sorted(k for k in keys if before.get(k) != after.get(k) or unknown.get(k) is True)


def check_plan(
    plan: dict[str, Any], manifest: dict[str, Any] | None = None, allow_delete: bool = False
) -> VerifyResult:
    result = VerifyResult(allow_delete=allow_delete)
    seen: set[str] = set()
    for rc in plan.get("resource_changes", []):
        if rc.get("mode") != "managed":
            continue
        address = rc["address"]
        seen.add(address)
        change = rc.get("change", {})
        actions = list(change.get("actions", []))
        importing = "importing" in change
        if actions == ["no-op"]:
            (result.imported if importing else result.unchanged).append(address)
        elif actions == ["forget"]:
            result.forgotten.append(address)
        elif actions == ["delete"]:
            result.deletes.append(Change(address, actions))
        elif actions == ["update"]:
            result.drift.append(Change(address, actions, importing, changed_attributes(change)))
        else:
            # create, delete+create, create+delete: apply would make or replace a resource.
            attrs = changed_attributes(change) if "delete" in actions else []
            result.blockers.append(Change(address, actions, importing, attrs))
    if manifest:
        expected = {e["address"] for e in manifest.get("entries", [])}
        result.not_in_plan = sorted(expected - seen)
    return result


def _run(runner: Runner, args: list[str], env: dict[str, str]) -> str:
    # The arguments are fixed here or come from the command line of the person running the tool.
    done = runner(args, capture_output=True, text=True, env=env, check=False)
    if done.returncode != 0:
        tail = "\n".join((done.stderr or done.stdout).strip().splitlines()[-20:])
        raise SystemExit(f"verify: `{' '.join(args[1:3])}` failed:\n{tail}")
    return done.stdout


def run_plan(
    tf_dir: Path,
    profile: str | None = None,
    terraform: str = "terraform",
    runner: Runner = subprocess.run,
) -> dict[str, Any]:
    """Run init, plan and show in `tf_dir`, and return the plan JSON. The binary plan file is
    removed afterwards: it can hold values of the resources."""
    binary = shutil.which(terraform) or terraform
    env = dict(os.environ)
    if profile:
        env["AWS_PROFILE"] = profile
    chdir = f"-chdir={tf_dir}"
    _run(runner, [binary, chdir, "init", "-input=false", "-no-color"], env)
    try:
        _run(runner, [binary, chdir, "plan", "-input=false", "-no-color", f"-out={PLAN_FILE}"], env)
        return json.loads(_run(runner, [binary, chdir, "show", "-json", PLAN_FILE], env))
    finally:
        (tf_dir / PLAN_FILE).unlink(missing_ok=True)


def verify(
    tf_dir: Path,
    plan_json: Path | None = None,
    profile: str | None = None,
    allow_delete: bool = False,
    runner: Runner = subprocess.run,
) -> VerifyResult:
    if plan_json:
        plan = json.loads(plan_json.read_text(encoding="utf-8"))
    else:
        plan = run_plan(tf_dir, profile, runner=runner)
    return check_plan(plan, read_manifest(tf_dir), allow_delete)


def render_markdown(result: VerifyResult) -> str:
    verdict = "ok: the plan changes nothing in AWS" if result.ok else "FAILED"
    if result.ok and result.deletes:
        verdict = "ok: only the reviewed deletes below"
    lines = [
        f"# Verify: {verdict}",
        "",
        "| What | Count |",
        "|---|---|",
        f"| Imported, no change | {len(result.imported)} |",
        f"| Already in state, no change | {len(result.unchanged)} |",
        f"| Forgotten (removed, kept in AWS) | {len(result.forgotten)} |",
        f"| Deleted in AWS on apply | {len(result.deletes)} |",
        f"| Drift (code differs from AWS) | {len(result.drift)} |",
        f"| Blockers (create or replace) | {len(result.blockers)} |",
        "",
    ]
    sections = (
        ("Blockers: apply would create or replace these", result.blockers),
        ("Drift: fix the code until these show no change", result.drift),
        ("Deleted in AWS on apply", result.deletes),
    )
    for title, changes in sections:
        if changes:
            lines += [f"## {title}", ""] + [f"- {c.describe()}" for c in changes] + [""]
    if result.not_in_plan:
        lines += ["## In the manifest, not in the plan (removed by cleanup?)", ""]
        lines += [f"- `{a}`" for a in result.not_in_plan] + [""]
    return "\n".join(lines)
