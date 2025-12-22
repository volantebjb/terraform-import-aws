import shutil
from pathlib import Path

import pytest

from aws_tf_import.cleanup import (
    DESTROY,
    FORGET,
    REMOVED_FILE,
    plan_cleanup,
    remove_blocks,
    render_markdown,
    top_level_blocks,
)
from aws_tf_import.models import Inventory

EXAMPLE = Path(__file__).parent.parent / "examples"
TRICKY = """# a comment with { a brace
resource "aws_iam_role" "a" {
  name = "a}"
  policy = <<EOF
{ "unclosed": {
EOF
  tags = { x = "${upper("}")}" }
}

/* block comment { */
// line comment {
import {
  to = aws_iam_role.a
  id = "a"
}

locals {
  b = "keep"
}
"""


def test_scanner_skips_braces_in_strings_comments_and_heredocs() -> None:
    blocks = top_level_blocks(TRICKY)
    assert [(b.kind, b.address) for b in blocks] == [
        ("resource", "aws_iam_role.a"),
        ("import", "aws_iam_role.a"),
        ("other", ""),
    ]
    text, removed = remove_blocks(TRICKY, {"aws_iam_role.a"})
    assert removed == ["resource aws_iam_role.a", "import aws_iam_role.a"]
    assert "locals {" in text
    assert "aws_iam_role" not in text
    assert "\n\n\n" not in text


@pytest.fixture
def tf(tmp_path: Path) -> Path:
    target = tmp_path / "tf"
    shutil.copytree(EXAMPLE / "terraform", target)
    return target


def inventory() -> Inventory:
    return Inventory.load(EXAMPLE / "classified.json")


def test_preview_writes_nothing(tf: Path) -> None:
    before = {p.name: p.read_text() for p in tf.iterdir()}
    plan = plan_cleanup(inventory(), tf, DESTROY)
    assert plan.candidates == [
        "instance_profile:legacy-etl",
        "policy:etl-only",
        "policy:unused-policy",
        "role:legacy-etl",
    ]
    assert "aws_iam_role_policy_attachment.legacy_etl__etl_only" in plan.addresses
    assert {p.name: p.read_text() for p in tf.iterdir()} == before
    assert "preview only" in render_markdown(plan, applied=False)


def test_destroy_mode_removes_blocks_and_keeps_backups(tf: Path) -> None:
    plan = plan_cleanup(inventory(), tf, DESTROY, apply=True)
    assert plan.missing == []
    roles = (tf / "iam_roles.tf").read_text()
    assert "legacy_etl" not in roles
    assert "app_server" in roles
    assert "legacy-etl" in (tf / "iam_roles.tf.bak").read_text()
    assert "unused_policy" not in (tf / "imports.tf").read_text()
    assert not (tf / REMOVED_FILE).exists()
    again = plan_cleanup(inventory(), tf, DESTROY)
    assert again.files == {}
    assert len(again.missing) == len(plan.addresses)
    assert "Not found in the files" in render_markdown(again, applied=False)


def test_forget_mode_writes_removed_blocks(tf: Path) -> None:
    (tf / REMOVED_FILE).write_text("# old\n")
    plan_cleanup(inventory(), tf, FORGET, apply=True)
    removed = (tf / REMOVED_FILE).read_text()
    assert removed.startswith("# old\n\nremoved {\n  from = aws_iam_instance_profile.legacy_etl")
    assert removed.count("destroy = false") == 6


def test_errors(tf: Path, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="mode"):
        plan_cleanup(inventory(), tf, "nuke")
    with pytest.raises(FileNotFoundError, match="generate"):
        plan_cleanup(inventory(), tmp_path, DESTROY)
