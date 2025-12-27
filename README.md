# aws-tf-import

Bring hand-made AWS IAM and S3 resources under Terraform with `import` blocks, and find the ones
you can delete.

| Step | Reads | Writes |
|---|---|---|
| `discover` | AWS, read-only | `inventory.json` |
| `classify` | `inventory.json` | a status per resource, Markdown and CSV reports |
| `generate` | `inventory.json` | `import` blocks, HCL, a manifest |
| `verify` | the generated folder | runs `terraform plan`; exit 1 unless every import changes nothing |
| `cleanup` | the classified inventory and the generated folder | a removal plan; `--apply` edits the `.tf` files |
| `compare` | the inventory and `.tf` folders or state files | what Terraform already manages |

Status rules: [`classify.py`](src/aws_tf_import/classify.py). Plan checks:
[`verify.py`](src/aws_tf_import/verify.py). Every option: `--help` on each command.

## Types

`aws-tf-import types` prints this table, and a test checks that it matches.

| Terraform type | Owner | Import ID |
|---|---|---|
| `aws_iam_policy` | policy | `policy ARN` |
| `aws_iam_group` | group | `group name` |
| `aws_iam_group_policy` | group | `group:policy` |
| `aws_iam_group_policy_attachment` | group | `group/policy-ARN` |
| `aws_iam_role` | role | `role name` |
| `aws_iam_role_policy` | role | `role:policy` |
| `aws_iam_role_policy_attachment` | role | `role/policy-ARN` |
| `aws_iam_user` | user | `user name` |
| `aws_iam_user_policy` | user | `user:policy` |
| `aws_iam_user_policy_attachment` | user | `user/policy-ARN` |
| `aws_iam_user_group_membership` | user | `user/group1/group2/...` |
| `aws_iam_instance_profile` | instance_profile | `instance profile name` |
| `aws_s3_bucket` | bucket | `bucket name` |
| `aws_s3_bucket_policy` | bucket | `bucket name` |
| `aws_s3_bucket_versioning` | bucket | `bucket name` |
| `aws_s3_bucket_server_side_encryption_configuration` | bucket | `bucket name` |
| `aws_s3_bucket_lifecycle_configuration` | bucket | `bucket name` |
| `aws_s3_bucket_public_access_block` | bucket | `bucket name` |

## Use

```bash
uv sync
uv run aws-tf-import discover --profile prod --out inventory.json
uv run aws-tf-import classify --inventory inventory.json --report classify.md
uv run aws-tf-import generate --inventory inventory.json --out-dir terraform --existing-tf ../infra
uv run aws-tf-import verify --tf-dir terraform --profile prod
uv run aws-tf-import cleanup --inventory inventory.json --tf-dir terraform --mode forget
```

On a real account:

1. `discover` and `classify`, then review the report with the resource owners.
2. `generate`, `verify` until it passes, then `terraform apply`. The apply only imports.
3. After a review window, `cleanup --apply`, `verify --allow-delete`, check the listed deletes,
   apply.

## Example

[`examples/`](examples) is the output for the fake account in
[`tests/fixtures/inventory.json`](tests/fixtures/inventory.json). `scripts/check-terraform.sh`
writes it again and fails if anything changed. Then it runs `terraform fmt -check`,
`terraform validate` and tflint on it. It makes no AWS call.

After a change to the generator, write it again:

```bash
uv run aws-tf-import classify --inventory tests/fixtures/inventory.json --out examples/classified.json \
  --as-of 2024-12-30T12:00:00Z --report examples/report.md --csv examples/report.csv
uv run aws-tf-import generate --inventory examples/classified.json --out-dir examples/terraform
```

## Develop

```bash
uv sync && lefthook install
uv run pytest
bash scripts/check-terraform.sh
```

| Hook | Checks |
|---|---|
| pre-commit | gitleaks, shellcheck, ruff, ruff format, ty, `terraform fmt` |
| commit-msg | the first line looks like `feat: text` |
| pre-push | pytest, `scripts/check-terraform.sh` |

There is no CI. Laptop tools with no pin file: tflint 0.59.1, gitleaks 8.28.0, shellcheck 0.11.0.
