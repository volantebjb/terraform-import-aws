import json
from pathlib import Path

from aws_tf_import.compare import compare, read_state, render_markdown
from aws_tf_import.models import Inventory

EXAMPLE = Path(__file__).parent.parent / "examples"


def inventory() -> Inventory:
    return Inventory.load(EXAMPLE / "classified.json")


def test_generated_code_counts_as_managed() -> None:
    result = compare(inventory(), [EXAMPLE / "terraform"])
    assert result.unmanaged == []
    assert result.terraform_only == []
    assert len(result.managed) == len(inventory().resources)


def test_resource_blocks_imports_and_unknowns(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(
        'resource "aws_iam_role" "a" {\n  name = "app-server"\n}\n'
        'resource "aws_iam_role" "b" {\n  name = var.name\n}\n'
        'resource "aws_iam_role" "gone" {\n  name = "deleted-in-aws"\n}\n'
        'resource "aws_vpc" "v" {}\n'
        "import {\n  to = aws_iam_policy.p\n"
        '  id = "arn:aws:iam::123456789012:policy/read-logs"\n}\n'
    )
    (tmp_path / "broken.tf").write_text("resource {{{")
    (tmp_path / ".terraform").mkdir()
    (tmp_path / ".terraform" / "skip.tf").write_text("not read {{{")
    result = compare(inventory(), [tmp_path])
    assert result.managed_keys == {"role:app-server", "policy:read-logs"}
    assert [f.key for f in result.terraform_only] == ["role:deleted-in-aws"]
    assert len(result.unreadable) == 1
    assert "broken.tf" in result.unreadable[0]
    text = render_markdown(result)
    assert "| Already in Terraform | 2 |" in text
    assert "deleted-in-aws" in text
    assert json.dumps(result.to_dict())


def test_module_key_and_heredoc_name(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(
        'resource "aws_iam_role" "a" {\n  name = <<-EOT\n    app-server\n  EOT\n}\n'
        'import {\n  to = module.m.aws_iam_group.g["k"]\n  id = "devs"\n}\n'
    )
    result = compare(inventory(), [tmp_path])
    found = result.managed + result.terraform_only
    assert {f.key: f.address for f in found} == {
        "role:app-server": "aws_iam_role.a",
        "group:devs": 'module.m.aws_iam_group.g["k"]',
    }


def test_state_file_with_modules(tmp_path: Path) -> None:
    state = {
        "version": 4,
        "resources": [
            {
                "mode": "managed",
                "type": "aws_s3_bucket",
                "name": "this",
                "module": 'module.logs["x"]',
                "instances": [{"index_key": 0, "attributes": {"bucket": "app-logs"}}],
            },
            {"mode": "data", "type": "aws_iam_role", "name": "d", "instances": []},
            {
                "mode": "managed",
                "type": "aws_iam_user",
                "name": "u",
                "instances": [{"attributes": {"name": "alice"}}],
            },
        ],
    }
    path = tmp_path / "terraform.tfstate"
    path.write_text(json.dumps(state))
    found = read_state(path)
    assert [f.address for f in found] == [
        'module.logs["x"].aws_s3_bucket.this[0]',
        "aws_iam_user.u",
    ]
    result = compare(inventory(), states=[path])
    assert result.managed_keys == {"bucket:app-logs", "user:alice"}
