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
[`verify.py`](src/aws_tf_import/verify.py). Supported types: `aws-tf-import types`. Every option:
`--help` on each command.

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

## Develop

```bash
uv sync && lefthook install
uv run pytest
bash scripts/check-terraform.sh
```

There is no CI; the hooks in [`lefthook.yml`](lefthook.yml) are the gate. Laptop tools with no pin
file: tflint 0.59.1, gitleaks 8.28.0, shellcheck 0.11.0.

[`examples/`](examples) is the output for [`tests/fixtures/inventory.json`](tests/fixtures/inventory.json).
After a change to the generator, write it again:

```bash
uv run aws-tf-import classify --inventory tests/fixtures/inventory.json --out examples/classified.json \
  --as-of 2024-12-30T12:00:00Z --report examples/report.md --csv examples/report.csv
uv run aws-tf-import generate --inventory examples/classified.json --out-dir examples/terraform
```
