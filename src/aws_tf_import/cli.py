"""Command line: one sub-command per pipeline step.

    discover -> classify -> generate -> compare -> cleanup

Each step reads and writes files, so a step can run again on its own, and only `discover`
needs AWS credentials.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from aws_tf_import.discover import SERVICES, discover, make_session

log = logging.getLogger("aws_tf_import")


def _services(value: str) -> tuple[str, ...]:
    chosen = tuple(s.strip() for s in value.split(",") if s.strip())
    bad = [s for s in chosen if s not in SERVICES]
    if bad or not chosen:
        raise argparse.ArgumentTypeError(f"services must be from {SERVICES}, got {value!r}")
    return chosen


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aws-tf-import",
        description="Bring hand-made AWS IAM and S3 resources under Terraform.",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logs")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("discover", help="read IAM and S3 into an inventory file (needs AWS)")
    p.add_argument("--profile", help="AWS profile name")
    p.add_argument("--region", default="us-east-1", help="region for the API calls")
    p.add_argument("--services", type=_services, default=SERVICES, help="iam,s3 (default both)")
    p.add_argument("--include", help="regex: keep only names that match")
    p.add_argument("--exclude", help="regex: skip names that match")
    p.add_argument("--out", type=Path, default=Path("inventory.json"))

    return parser


def run(args: argparse.Namespace) -> int:
    if args.command == "discover":
        inventory = discover(
            make_session(args.profile, args.region), args.services, args.include, args.exclude
        )
        inventory.save(args.out)
        print(f"{len(inventory.resources)} resources, {len(inventory.errors)} errors -> {args.out}")
        return 0
    return 0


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
