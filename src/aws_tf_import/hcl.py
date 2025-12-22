"""Write HCL text that `terraform fmt` leaves unchanged.

`terraform fmt` aligns the `=` of attributes that sit on consecutive lines, each on one line. An
attribute whose value spans many lines is never aligned with its neighbours. The writer follows
the same rule, so the generated files pass `terraform fmt -check` without a Terraform binary.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

INDENT = "  "
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
_INLINE_LIST_MAX = 80
_FIRST_PRINTABLE = 0x20  # characters below this are control characters


@dataclass(frozen=True)
class Expr:
    """A raw HCL expression, written as is (a reference such as `aws_iam_role.app.name`)."""

    text: str


@dataclass(frozen=True)
class JsonEncode:
    """A JSON document written as `jsonencode({...})`, so a plan shows each changed key."""

    value: Any


@dataclass
class Block:
    """An HCL block: `type "label" { ... }`. Items are attributes, nested blocks or blank lines."""

    type: str
    labels: list[str] = field(default_factory=list)
    items: list[Attr | Block | None] = field(default_factory=list)

    def attr(self, key: str, value: Any) -> Block:
        self.items.append(Attr(key, value))
        return self

    def block(self, child: Block) -> Block:
        self.items.append(child)
        return self

    def blank(self) -> Block:
        self.items.append(None)
        return self


@dataclass(frozen=True)
class Attr:
    key: str
    value: Any


def quote(text: str) -> str:
    """Return an HCL string literal. `${` and `%{` are escaped, so AWS policy variables such as
    `${aws:username}` stay literal text and are not read as Terraform templates."""
    out = []
    for ch in text:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif ord(ch) < _FIRST_PRINTABLE:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    escaped = "".join(out)
    escaped = escaped.replace("${", "$${").replace("%{", "%%{")
    return f'"{escaped}"'


def object_key(key: str) -> str:
    return key if _IDENTIFIER.match(key) else quote(key)


def render_value(value: Any, depth: int) -> str:
    """Render one expression. `depth` is the indent level of the line the value starts on."""
    if isinstance(value, Expr):
        return value.text
    if isinstance(value, JsonEncode):
        return f"jsonencode({render_value(value.value, depth)})"
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return json.dumps(value)
    if isinstance(value, str):
        return quote(value)
    if isinstance(value, dict):
        return _render_object(value, depth)
    if isinstance(value, list | tuple):
        return _render_list(list(value), depth)
    raise TypeError(f"cannot render {type(value).__name__} as HCL")


def _render_list(items: list[Any], depth: int) -> str:
    if not items:
        return "[]"
    if all(not isinstance(i, dict | list | tuple | JsonEncode) for i in items):
        inline = "[" + ", ".join(render_value(i, depth) for i in items) + "]"
        if len(inline) <= _INLINE_LIST_MAX:
            return inline
    pad = INDENT * (depth + 1)
    lines = [f"{pad}{render_value(i, depth + 1)}," for i in items]
    return "[\n" + "\n".join(lines) + "\n" + INDENT * depth + "]"


def _render_object(obj: dict[str, Any], depth: int) -> str:
    if not obj:
        return "{}"
    attrs: list[Attr | Block | None] = [Attr(object_key(k), v) for k, v in obj.items()]
    body = _render_items(attrs, depth + 1, keys_ready=True)
    return "{\n" + body + INDENT * depth + "}"


def _render_items(items: list[Attr | Block | None], depth: int, keys_ready: bool = False) -> str:
    pad = INDENT * depth
    rendered: list[tuple[str, str, str] | str] = []
    for item in items:
        if item is None:
            rendered.append("\n")
        elif isinstance(item, Block):
            rendered.append(render_block(item, depth))
        else:
            key = item.key if keys_ready else _block_attr_key(item.key)
            rendered.append(("attr", key, render_value(item.value, depth)))

    out: list[str] = []
    run: list[tuple[str, str]] = []

    def flush() -> None:
        width = max((len(k) for k, _ in run), default=0)
        out.extend(f"{pad}{k.ljust(width)} = {v}\n" for k, v in run)
        run.clear()

    for entry in rendered:
        if isinstance(entry, tuple):
            _, key, value = entry
            if "\n" in value:
                flush()
                out.append(f"{pad}{key} = {value}\n")
            else:
                run.append((key, value))
        else:
            flush()
            out.append(entry)
    flush()
    return "".join(out)


def _block_attr_key(key: str) -> str:
    if not _IDENTIFIER.match(key):
        raise ValueError(f"invalid attribute name: {key!r}")
    return key


def render_block(block: Block, depth: int = 0) -> str:
    pad = INDENT * depth
    head = " ".join([block.type, *(quote(label) for label in block.labels)])
    if not block.items:
        return f"{pad}{head} {{}}\n"
    return f"{pad}{head} {{\n{_render_items(block.items, depth + 1)}{pad}}}\n"


def render_file(blocks: list[Block], header: str = "") -> str:
    """Render top-level blocks with one blank line between them."""
    parts = [render_block(b) for b in blocks]
    text = "\n".join(parts)
    if header:
        text = header.rstrip("\n") + "\n\n" + text
    return text
