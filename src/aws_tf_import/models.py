"""The inventory: every discovered resource, saved as one JSON file between the pipeline steps."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1

ROLE = "role"
POLICY = "policy"
USER = "user"
GROUP = "group"
INSTANCE_PROFILE = "instance_profile"
BUCKET = "bucket"

IAM_KINDS = (ROLE, POLICY, USER, GROUP, INSTANCE_PROFILE)
KINDS = (*IAM_KINDS, BUCKET)


@dataclass
class Resource:
    """One top-level AWS resource. Its sub-resources (inline policies, attachments, bucket
    settings) live in `data`, so a resource is imported, compared and deleted as one unit."""

    kind: str
    name: str
    arn: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    status: str = ""
    delete: bool = False
    reason: str = ""
    findings: list[str] = field(default_factory=list)
    # Reads that failed in discover. A resource with errors is never a cleanup candidate.
    errors: list[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.name}"

    @property
    def service(self) -> str:
        return "s3" if self.kind == BUCKET else "iam"


@dataclass
class Inventory:
    account_id: str
    discovered_at: str
    resources: list[Resource] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    classified_at: str = ""
    stale_days: int | None = None

    def by_kind(self, kind: str) -> list[Resource]:
        return [r for r in self.resources if r.kind == kind]

    def find(self, kind: str, name: str) -> Resource | None:
        for r in self.resources:
            if r.kind == kind and r.name == name:
                return r
        return None

    def to_dict(self) -> dict[str, Any]:
        return {"schema_version": SCHEMA_VERSION, **asdict(self)}

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(self.to_dict(), indent=2, sort_keys=False, default=str)
        path.write_text(text + "\n", encoding="utf-8", newline="\n")

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Inventory:
        version = raw.get("schema_version")
        if version != SCHEMA_VERSION:
            raise ValueError(f"inventory schema_version {version!r} is not {SCHEMA_VERSION}")
        resources = [Resource(**r) for r in raw.get("resources", [])]  # ty: ignore[missing-argument]
        for r in resources:
            if r.kind not in KINDS:
                raise ValueError(f"unknown resource kind {r.kind!r} for {r.name!r}")
        return cls(
            account_id=raw.get("account_id", ""),
            discovered_at=raw.get("discovered_at", ""),
            resources=resources,
            errors=list(raw.get("errors", [])),
            classified_at=raw.get("classified_at", ""),
            stale_days=raw.get("stale_days"),
        )

    @classmethod
    def load(cls, path: Path) -> Inventory:
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))
