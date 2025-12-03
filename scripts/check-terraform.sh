#!/usr/bin/env bash
# Checks the Terraform that the tool writes, with no AWS call:
#   1. writes the example again from the test inventory and compares it with examples/terraform
#   2. terraform fmt -check, terraform validate and tflint on the example
#   3. the same on a copy after `cleanup --mode forget --apply`
# Needs uv, Terraform 1.13.1 and tflint. The lefthook pre-push hook runs it.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

for tool in uv terraform tflint; do
  if ! command -v "$tool" >/dev/null; then
    echo "check-terraform: $tool is not installed (winget install $tool, or brew install $tool)" >&2
    exit 1
  fi
done

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

echo "--- write the example again"
uv run --quiet aws-tf-import classify --inventory tests/fixtures/inventory.json \
  --out "$work/classified.json" --as-of 2024-12-30T12:00:00Z >/dev/null
uv run --quiet aws-tf-import generate --inventory "$work/classified.json" \
  --out-dir "$work/terraform" >/dev/null
if ! diff -r --strip-trailing-cr examples/terraform "$work/terraform"; then
  echo "check-terraform: examples/terraform is out of date; write it again (see README)" >&2
  exit 1
fi

check() {
  local dir=$1
  echo "--- $dir"
  terraform fmt -check -diff "$dir"
  terraform -chdir="$dir" init -backend=false -input=false >/dev/null
  terraform -chdir="$dir" validate
  tflint --chdir="$dir"
}

cp -R examples/terraform "$work/example"
check "$work/example"

cp -R examples/terraform "$work/forget"
uv run --quiet aws-tf-import cleanup --inventory examples/classified.json \
  --tf-dir "$work/forget" --mode forget --apply >/dev/null
check "$work/forget"

echo "check-terraform: ok"
