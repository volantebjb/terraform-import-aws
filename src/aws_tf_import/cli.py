"""Command line: one sub-command per pipeline step.

    discover -> classify -> generate -> verify -> cleanup     (compare at any time)

Each step reads and writes files, so a step can run again on its own. `discover` reads AWS;
`verify` runs `terraform plan`, which also reads AWS. The other steps work offline.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Callable, Sequence
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

from aws_tf_import import tftypes
from aws_tf_import.classify import DEFAULT_STALE_DAYS, classify, parse_time
from aws_tf_import.cleanup import MODES, plan_cleanup
from aws_tf_import.cleanup import render_markdown as cleanup_markdown
from aws_tf_import.compare import compare
from aws_tf_import.compare import render_markdown as compare_markdown
from aws_tf_import.discover import SERVICES, discover, make_session
from aws_tf_import.generate import generate
from aws_tf_import.models import Inventory
from aws_tf_import.report import to_csv, to_markdown
from aws_tf_import.verify import render_markdown as verify_markdown
from aws_tf_import.verify import verify

log = logging.getLogger("aws_tf_import")

Command = Callable[[argparse.Namespace], int]


def _services(value: str) -> tuple[str, ...]:
    chosen = tuple(s.strip() for s in value.split(",") if s.strip())
    bad = [s for s in chosen if s not in SERVICES]
    if bad or not chosen:
        raise argparse.ArgumentTypeError(f"services must be from {SERVICES}, got {value!r}")
    return chosen


def _as_of(value: str) -> datetime:
    parsed = parse_time(value)
    if parsed is None:
        raise argparse.ArgumentTypeError("--as-of needs an ISO date, for example 2025-03-31")
    return parsed


def _write(path: Path | None, text: str) -> None:
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        log.info("wrote %s", path)


def _load_classified(path: Path, command: str) -> Inventory:
    inventory = Inventory.load(path)
    if not inventory.classified_at:
        raise SystemExit(f"{command}: the inventory is not classified; run `classify` first")
    return inventory


# Commands


def cmd_discover(args: argparse.Namespace) -> int:
    inventory = discover(
        make_session(args.profile, args.region), args.services, args.include, args.exclude
    )
    inventory.save(args.out)
    print(f"{len(inventory.resources)} resources, {len(inventory.errors)} errors -> {args.out}")
    if inventory.errors:
        # The file is still written. Resources with errors are never cleanup candidates.
        print("discover: some reads failed; see the warnings above", file=sys.stderr)
        return 1
    return 0


def cmd_classify(args: argparse.Namespace) -> int:
    inventory = Inventory.load(args.inventory)
    classify(inventory, args.stale_days, args.as_of)
    inventory.save(args.out or args.inventory)
    _write(args.report, to_markdown(inventory))
    _write(args.csv, to_csv(inventory))
    candidates = sum(r.delete for r in inventory.resources)
    print(f"{len(inventory.resources)} resources, {candidates} cleanup candidates")
    return 0


def cmd_generate(args: argparse.Namespace) -> int:
    if args.skip_candidates:
        inventory = _load_classified(args.inventory, "generate --skip-candidates")
    else:
        inventory = Inventory.load(args.inventory)
    skip: set[str] = set()
    if args.existing_tf or args.existing_state:
        skip = compare(inventory, args.existing_tf, args.existing_state).managed_keys
    gen = generate(inventory, args.out_dir, args.region, skip, args.skip_candidates)
    print(f"{len(gen.entries)} import blocks -> {args.out_dir} ({len(skip)} already managed)")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    if not args.tf_dir and not args.state:
        raise SystemExit("compare: give at least one --tf-dir or --state")
    result = compare(Inventory.load(args.inventory), args.tf_dir, args.state)
    text = compare_markdown(result)
    _write(args.report, text)
    _write(args.json, json.dumps(result.to_dict(), indent=2) + "\n")
    if not args.report:
        print(text)
    return 0


def cmd_cleanup(args: argparse.Namespace) -> int:
    inventory = _load_classified(args.inventory, "cleanup")
    plan = plan_cleanup(inventory, args.tf_dir, args.mode, args.apply)
    text = cleanup_markdown(plan, args.apply)
    _write(args.report, text)
    print(text)
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    result = verify(args.tf_dir, args.plan_json, args.profile, args.allow_delete)
    text = verify_markdown(result)
    _write(args.report, text)
    print(text)
    return 0 if result.ok else 1


def cmd_types(_: argparse.Namespace) -> int:
    print(tftypes.render_table(), end="")
    return 0


# Parser


def _sub(sub: argparse._SubParsersAction, name: str, func: Command, summary: str) -> Any:
    p = sub.add_parser(name, help=summary, description=summary)
    p.set_defaults(func=func)
    return p


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aws-tf-import",
        description="Bring hand-made AWS IAM and S3 resources under Terraform.",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logs")
    parser.add_argument("--version", action="version", version=version("aws-tf-import"))
    sub = parser.add_subparsers(dest="command", required=True)

    p = _sub(sub, "discover", cmd_discover, "read IAM and S3 into an inventory file (needs AWS)")
    p.add_argument("--profile", help="AWS profile name")
    p.add_argument("--region", default="us-east-1", help="region for the API calls")
    p.add_argument("--services", type=_services, default=SERVICES, help="iam,s3 (default both)")
    p.add_argument("--include", help="regex: keep only names that match")
    p.add_argument("--exclude", help="regex: skip names that match")
    p.add_argument("--out", type=Path, default=Path("inventory.json"))

    p = _sub(sub, "classify", cmd_classify, "mark used, stale and not used resources")
    p.add_argument("--inventory", type=Path, default=Path("inventory.json"))
    p.add_argument("--stale-days", type=int, default=DEFAULT_STALE_DAYS)
    p.add_argument("--as-of", type=_as_of, help="classify as of this time (default: now)")
    p.add_argument("--out", type=Path, help="write here (default: overwrite --inventory)")
    p.add_argument("--report", type=Path, help="write a Markdown report")
    p.add_argument("--csv", type=Path, help="write a CSV report")

    p = _sub(sub, "generate", cmd_generate, "write import blocks and HCL")
    p.add_argument("--inventory", type=Path, default=Path("inventory.json"))
    p.add_argument("--out-dir", type=Path, default=Path("terraform"))
    p.add_argument("--region", default="us-east-1", help="region of the default provider")
    p.add_argument(
        "--existing-tf",
        type=Path,
        action="append",
        default=[],
        help="skip resources already in this Terraform folder (repeatable)",
    )
    p.add_argument(
        "--existing-state",
        type=Path,
        action="append",
        default=[],
        help="skip resources already in this state file (repeatable)",
    )
    p.add_argument(
        "--skip-candidates", action="store_true", help="do not import cleanup candidates"
    )

    p = _sub(sub, "verify", cmd_verify, "run terraform plan and fail if the import changes AWS")
    p.add_argument("--tf-dir", type=Path, default=Path("terraform"))
    p.add_argument("--profile", help="AWS profile for terraform plan")
    p.add_argument(
        "--plan-json", type=Path, help="read this plan (terraform show -json) instead of planning"
    )
    p.add_argument(
        "--allow-delete",
        action="store_true",
        help="deletes are expected (after cleanup --mode destroy); list them, do not fail",
    )
    p.add_argument("--report", type=Path, help="write the result as Markdown")

    p = _sub(sub, "compare", cmd_compare, "compare the inventory with existing Terraform")
    p.add_argument("--inventory", type=Path, default=Path("inventory.json"))
    p.add_argument("--tf-dir", type=Path, action="append", default=[])
    p.add_argument("--state", type=Path, action="append", default=[])
    p.add_argument("--report", type=Path, help="write a Markdown report")
    p.add_argument("--json", type=Path, help="write the result as JSON")

    p = _sub(sub, "cleanup", cmd_cleanup, "plan removal of not used resources from the code")
    p.add_argument("--inventory", type=Path, default=Path("inventory.json"))
    p.add_argument("--tf-dir", type=Path, default=Path("terraform"))
    p.add_argument(
        "--mode",
        choices=MODES,
        default="destroy",
        help="destroy: delete in AWS on apply; forget: removed blocks, keep in AWS",
    )
    p.add_argument("--apply", action="store_true", help="write the changes (default: preview)")
    p.add_argument("--report", type=Path, help="write the plan as Markdown")

    _sub(sub, "types", cmd_types, "list the Terraform types and their import ID formats")
    return parser


def run(args: argparse.Namespace) -> int:
    return args.func(args)


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(message)s",
        stream=sys.stderr,
    )
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
