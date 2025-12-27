"""The verify step, with plan JSON in the shape of Terraform 1.13 (`terraform show -json`)."""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from aws_tf_import import cli
from aws_tf_import.verify import PLAN_FILE, check_plan, render_markdown, run_plan, verify

EXAMPLE = Path(__file__).parent.parent / "examples" / "terraform"


def rc(address: str, actions: list[str], importing: bool = False, **change: Any) -> dict:
    body: dict[str, Any] = {"actions": actions, "before": None, "after": None, **change}
    if importing:
        body["importing"] = {"id": address.split(".")[-1]}
    return {"address": address, "mode": "managed", "type": address.split(".")[0], "change": body}


CLEAN = {
    "format_version": "1.2",
    "resource_changes": [
        rc("aws_iam_role.app", ["no-op"], importing=True),
        rc("aws_iam_role.old", ["no-op"]),
        rc("aws_iam_role.gone", ["forget"]),
        {"address": "data.aws_caller_identity.me", "mode": "data", "change": {"actions": ["read"]}},
    ],
}


def test_a_clean_import_is_ok() -> None:
    result = check_plan(CLEAN)
    assert result.ok
    assert result.imported == ["aws_iam_role.app"]
    assert result.unchanged == ["aws_iam_role.old"]
    assert result.forgotten == ["aws_iam_role.gone"]
    assert render_markdown(result).startswith("# Verify: ok: the plan changes nothing")


def test_drift_names_the_changed_attributes() -> None:
    plan = {
        "resource_changes": [
            rc(
                "aws_iam_role.app",
                ["update"],
                importing=True,
                before={"name": "app", "max_session_duration": 3600, "tags": {}},
                after={"name": "app", "max_session_duration": 7200, "tags": {}},
                after_unknown={"arn": False, "tags_all": True},
            )
        ]
    }
    result = check_plan(plan)
    assert not result.ok
    assert result.drift[0].attributes == ["max_session_duration", "tags_all"]
    text = render_markdown(result)
    assert "# Verify: FAILED" in text
    assert "`aws_iam_role.app` (import, update: max_session_duration, tags_all)" in text


def test_create_and_replace_are_blockers() -> None:
    plan = {
        "resource_changes": [
            rc("aws_s3_bucket.new", ["create"]),
            rc(
                "aws_iam_role.r",
                ["delete", "create"],
                before={"name": "a"},
                after={"name": "b"},
            ),
        ]
    }
    result = check_plan(plan)
    assert not result.ok
    assert [c.address for c in result.blockers] == ["aws_s3_bucket.new", "aws_iam_role.r"]
    assert result.blockers[1].attributes == ["name"]


def test_deletes_fail_unless_allowed() -> None:
    plan = {"resource_changes": [rc("aws_iam_role.legacy", ["delete"])]}
    assert not check_plan(plan).ok
    allowed = check_plan(plan, allow_delete=True)
    assert allowed.ok
    text = render_markdown(allowed)
    assert "ok: only the reviewed deletes" in text
    assert "`aws_iam_role.legacy` (delete)" in text


def test_manifest_addresses_missing_from_the_plan_are_listed() -> None:
    manifest = {"entries": [{"address": "aws_iam_role.app"}, {"address": "aws_iam_role.cut"}]}
    result = check_plan(CLEAN, manifest)
    assert result.not_in_plan == ["aws_iam_role.cut"]
    assert "removed by cleanup?" in render_markdown(result)


class FakeTerraform:
    """Stands in for subprocess.run: records the commands and answers like Terraform."""

    def __init__(self, fail_on: str | None = None) -> None:
        self.calls: list[list[str]] = []
        self.env: dict[str, str] = {}
        self.fail_on = fail_on

    def __call__(self, args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        self.env = kwargs["env"]
        command = args[2]
        if command == self.fail_on:
            return subprocess.CompletedProcess(args, 1, "", "Error: no valid credential sources")
        if command == "plan":
            Path(args[1].removeprefix("-chdir="), PLAN_FILE).write_text("binary plan")
        out = json.dumps(CLEAN) if command == "show" else ""
        return subprocess.CompletedProcess(args, 0, out, "")


def test_run_plan_runs_init_plan_show_and_removes_the_plan(tmp_path: Path) -> None:
    fake = FakeTerraform()
    plan = run_plan(tmp_path, profile="audit", runner=fake)
    assert plan == CLEAN
    assert [c[2] for c in fake.calls] == ["init", "plan", "show"]
    assert fake.calls[1][-1] == f"-out={PLAN_FILE}"
    assert fake.env["AWS_PROFILE"] == "audit"
    assert not (tmp_path / PLAN_FILE).exists()


def test_a_failed_plan_stops_with_terraform_message(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="no valid credential sources"):
        run_plan(tmp_path, runner=FakeTerraform(fail_on="plan"))
    assert not (tmp_path / PLAN_FILE).exists()


def test_verify_reads_the_manifest_of_the_folder() -> None:
    result = verify(EXAMPLE, runner=FakeTerraform())
    assert result.imported == ["aws_iam_role.app"]
    assert "aws_iam_role.app_server" in result.not_in_plan


def test_cli_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    clean, drift = tmp_path / "clean.json", tmp_path / "drift.json"
    clean.write_text(json.dumps(CLEAN))
    drift.write_text(json.dumps({"resource_changes": [rc("aws_iam_role.a", ["update"])]}))
    report = tmp_path / "verify.md"
    args = ["verify", "--tf-dir", str(tmp_path), "--plan-json"]
    assert cli.main([*args, str(clean), "--report", str(report)]) == 0
    assert report.read_text().startswith("# Verify: ok")
    assert cli.main([*args, str(drift)]) == 1
    assert "FAILED" in capsys.readouterr().out
