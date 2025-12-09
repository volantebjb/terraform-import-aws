# aws-tf-import

Bring hand-made AWS IAM and S3 resources under Terraform with `import` blocks, and find the ones
you can delete.

| Step | Reads | Writes |
|---|---|---|
| `discover` | AWS, read-only | `inventory.json` |
| `classify` | `inventory.json` | a status per resource, Markdown and CSV reports |
| `generate` | `inventory.json` | `import` blocks, HCL, a manifest |
| `cleanup` | the classified inventory and the generated folder | a removal plan; `--apply` edits the `.tf` files |
| `compare` | the inventory and `.tf` folders or state files | what Terraform already manages |

Status rules: [`classify.py`](src/aws_tf_import/classify.py). Every option: `--help` on each
command.

## Use

```bash
uv sync
uv run aws-tf-import discover --profile prod --out inventory.json
uv run aws-tf-import classify --inventory inventory.json --report classify.md
uv run aws-tf-import generate --inventory inventory.json --out-dir terraform --existing-tf ../infra
terraform -chdir=terraform init && terraform -chdir=terraform plan
uv run aws-tf-import cleanup --inventory inventory.json --tf-dir terraform --mode forget
```

On a real account:

1. `discover` and `classify`, then review the report with the resource owners.
2. `generate`, then `terraform plan`. The plan must show imports only, with no change. Then
   `terraform apply`.
3. After a review window, `cleanup --apply`, `terraform plan`, check the listed deletes, apply.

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
