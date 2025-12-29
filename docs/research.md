# Other tools

"Not verified" means no primary source was found.

## Tools

| Tool | License | Status | IAM | S3 sub-resources | Used / unused | Cleanup | Module output |
|---|---|---|---|---|---|---|---|
| Terraform `import` blocks + `plan -generate-config-out` | BUSL-1.1 (Terraform) | In Terraform since 1.5, still marked experimental | yes, any type | yes, any type | no | no | no |
| Terraformer | Apache-2.0 | Last release 0.8.30 | yes | bucket only | no | no | no |
| former2 | MIT | Active, browser based | yes (needs the browser extension) | partly | no | no | no |
| aws2tf | MIT-0 | Active | yes | yes | no | no | no |
| Terracognita | MIT | Stale | yes | old provider (v4) | no | no | partly (`--module`) |
| AWS CloudFormation IaC generator | AWS service | Active | CloudFormation only, no Terraform | n/a | no | no | no |
| Firefly, ControlMonkey | Commercial | Active | yes | yes | Not verified | Not verified | Firefly says yes |

### Terraform `import` blocks and `-generate-config-out`

- An `import { to = ..., id = ... }` block tells Terraform that a resource already exists. `terraform plan`
  shows the import, and `apply` writes it to the state. Nothing changes in AWS.
- `terraform plan -generate-config-out=generated.tf` writes a `resource` block for each import target that
  has no config yet. The docs call the output Terraform's "best guess". It is still marked experimental.
- The output is flat: literal values, no references between resources, no `for_each`, no modules.
  Arguments that conflict with each other can make the output invalid, so a person must fix it.
- Source: <https://developer.hashicorp.com/terraform/language/import/generating-configuration>

### Terraformer

- Writes `.tf` and `.tfstate` files for many providers. It targets Terraform 0.13 syntax and old AWS
  provider versions. For S3 it writes only `aws_s3_bucket`, in the old style (versioning and
  encryption inside the bucket block, which provider v4+ split into separate resources).
- Source: <https://github.com/GoogleCloudPlatform/terraformer>

### former2

- Runs in the browser with the AWS JavaScript SDK (read-only). It writes CloudFormation, Terraform, CDK,
  Pulumi and more. IAM and S3 need a browser extension because of the browser's CORS limit.
- It writes code only: no import blocks, no state.
- Source: <https://github.com/iann0036/former2>

### aws2tf

- A Python tool. It writes `import` blocks, runs `terraform plan -generate-config-out`, then cleans the
  HCL: it turns literal values into references and finds dependencies. It claims about 1,600 types.
- Output is flat, local state only.
- Source: <https://github.com/aws-samples/aws2tf>

### Other

- Terracognita: stale, pinned to Terraform 1.1.9 and AWS provider v4.9.0.
  <https://github.com/cycloidio/terracognita>
- CloudFormation IaC generator: CloudFormation or CDK only, 500 resources per template.
  <https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/generate-IaC.html>
- Firefly and ControlMonkey: paid products. Details not verified.
- `terraform-aws-modules/iam`: Apache-2.0.
  <https://github.com/terraform-aws-modules/terraform-aws-iam>

## Import methods

Oldest first. `terraform query` (Terraform 1.14) is newer than the versions this repo pins, so it
is not used.

| Method | Writes the state | Code | Review before the state changes | Fits this tool |
|---|---|---|---|---|
| `terraform import` command (one resource per run) | Terraform, at once, no plan | none: you write it by hand | no | no: one call per resource, nothing to review |
| Terraformer | Terraformer writes a `terraform.tfstate` file itself | its own HCL, old syntax | no: the state exists before any plan | no, see below |
| former2 | not written: code only | its own HCL | n/a | no: no import at all |
| `import` blocks (Terraform 1.5+) | Terraform, on `apply`, after a plan | you bring it | yes: `plan` shows every import | **yes: this tool writes them** |
| `import` blocks + `plan -generate-config-out` | as above | Terraform's flat "best guess" | yes | partly: see "Not called at run time" below |

Not Terraformer, because:

1. It writes the state file itself. Nothing is planned or reviewed before Terraform thinks it owns
   the resources. With `import` blocks, `plan` shows each import first, and the `verify` step fails
   unless the import changes nothing.
2. Its output targets old Terraform and AWS provider versions. For S3 it writes only
   `aws_s3_bucket` with versioning and encryption inside the bucket block. AWS provider v4+ split
   those into separate resources, so on provider 6.x that code plans changes.
3. Its state is a separate file per service. Moving it into a real backend is a manual step.
4. It has no idea of used or unused resources, and no cleanup.

Worth taking from the older tools: Terraform's `-generate-config-out` as a fallback for resource
types that the type registry does not know yet. The tool's own HCL stays the default, because it
has references between resources and passes `verify`.

## Reused

| Item | Use | License check |
|---|---|---|
| Terraform `import` blocks | The tool writes them. Terraform does the import. | Built into Terraform; the tool only writes text files |
| `terraform fmt` and `terraform validate` | The check script and the git hook test the generated code with them | Run as a tool, not shipped |
| boto3 | AWS API calls | Apache-2.0 |
| python-hcl2 | Reads existing `.tf` files for the compare step | MIT |
| moto | Fake AWS in the tests | Apache-2.0 |

No code is copied from the tools above. aws2tf (MIT-0) and Terraformer (Apache-2.0) would allow it,
but the HCL here comes straight from the API data, so their code is not needed.

Not called at run time: `-generate-config-out`. Reasons:

1. It is experimental, and its output often needs hand fixes.
2. It needs AWS credentials at `plan` time. The `generate` step works from a saved inventory file,
   so it runs offline and in tests.
3. The API already gives every value, so the tool writes clean HCL with references between
   resources (for example `role = aws_iam_role.app.name`).

## Strengths

None of the tools above answers "which of these resources should be imported, and which should be
deleted?".

| Need | Other tools | This tool |
|---|---|---|
| Find hand-made resources | yes | yes (IAM and S3, all regions for S3) |
| Skip resources AWS owns (service-linked roles, AWS-managed policies) | partly | yes |
| Classify used / old-used / not used (90-day rule) | no | yes, from IAM last-used data |
| Policies that are only attached to unused roles | no | yes |
| S3 security gaps (no public access block, no encryption, no versioning) | no | yes, as findings |
| Skip what is already in Terraform | no (aws2tf skips only its own) | yes, `compare` reads your `.tf` files |
| Clean, readable HCL with references | aws2tf (post-processing) | yes |
| A cleanup plan that edits Terraform code, not AWS | no | yes: delete blocks, or `removed` blocks with `destroy = false` |
| Dry run by default | n/a | yes, `--apply` to write |

Module output (the official `terraform-aws-modules` modules) is not in this version: flat resources
are easier to check with `terraform validate` offline. It is a possible next step.
