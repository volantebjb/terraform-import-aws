"""Reports of the classify step: a Markdown summary for people and a CSV for spreadsheets."""

from __future__ import annotations

import csv
import io
from collections import Counter

from aws_tf_import.models import Inventory

CSV_FIELDS = ("kind", "name", "arn", "status", "delete", "reason", "findings")


def to_csv(inventory: Inventory) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_FIELDS, lineterminator="\n")
    writer.writeheader()
    for r in inventory.resources:
        writer.writerow(
            {
                "kind": r.kind,
                "name": r.name,
                "arn": r.arn,
                "status": r.status,
                "delete": "yes" if r.delete else "no",
                "reason": r.reason,
                "findings": "; ".join(r.findings),
            }
        )
    return buf.getvalue()


def to_markdown(inventory: Inventory) -> str:
    counts = Counter((r.kind, r.status) for r in inventory.resources)
    lines = [
        "# Inventory classification",
        "",
        f"- Account: `{inventory.account_id}`",
        f"- Discovered: {inventory.discovered_at}",
        f"- Classified: {inventory.classified_at} (window: {inventory.stale_days} days)",
        "",
        "| Kind | Status | Count |",
        "|---|---|---|",
    ]
    lines += [f"| {k} | {s} | {n} |" for (k, s), n in sorted(counts.items())]
    candidates = [r for r in inventory.resources if r.delete]
    lines += ["", f"## Cleanup candidates ({len(candidates)})", ""]
    lines += [f"- `{r.key}`: {r.reason}" for r in candidates] or ["None."]
    flagged = [r for r in inventory.resources if r.findings]
    if flagged:
        lines += ["", "## S3 findings", ""]
        lines += [f"- `{r.name}`: {'; '.join(r.findings)}" for r in flagged]
    if inventory.errors:
        lines += ["", "## Errors during discovery", ""] + [f"- {e}" for e in inventory.errors]
    return "\n".join(lines) + "\n"
