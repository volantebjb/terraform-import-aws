import pytest

from aws_tf_import.hcl import (
    Block,
    Expr,
    JsonEncode,
    quote,
    render_block,
    render_file,
    render_value,
)


def test_quote_escapes_quotes_newlines_and_templates() -> None:
    assert quote('a"b') == '"a\\"b"'
    assert quote("a\\b") == '"a\\\\b"'
    assert quote("l1\nl2\r\t") == '"l1\\nl2\\r\\t"'
    assert quote("\x01") == '"\\u0001"'
    assert quote("${aws:username} %{if}") == '"$${aws:username} %%{if}"'


def test_consecutive_one_line_attributes_are_aligned() -> None:
    block = Block("resource", ["t", "n"]).attr("a", 1).attr("long_name", "x")
    assert render_block(block) == 'resource "t" "n" {\n  a         = 1\n  long_name = "x"\n}\n'


def test_multi_line_attribute_is_never_aligned() -> None:
    block = Block("b").attr("a", 1).attr("tags", {"k": "v"}).attr("bb", 2).attr("ccc", 3)
    assert render_block(block) == (
        'b {\n  a = 1\n  tags = {\n    k = "v"\n  }\n  bb  = 2\n  ccc = 3\n}\n'
    )


def test_nested_block_and_blank_line_break_alignment() -> None:
    inner = Block("inner").attr("x", True)
    block = Block("b").attr("a", 1).blank().attr("long", 2).block(inner).attr("c", None)
    assert render_block(block) == (
        "b {\n  a = 1\n\n  long = 2\n  inner {\n    x = true\n  }\n  c = null\n}\n"
    )


def test_object_keys_are_quoted_when_not_identifiers() -> None:
    out = render_value({"aws:SourceArn": "x", "Plain": 1}, 0)
    assert out == '{\n  "aws:SourceArn" = "x"\n  Plain           = 1\n}'


def test_lists_inline_when_short_and_multi_line_when_long() -> None:
    assert render_value([], 0) == "[]"
    assert render_value(["a", 1], 0) == '["a", 1]'
    long = ["x" * 50, "y" * 50]
    assert render_value(long, 0) == f'[\n  "{"x" * 50}",\n  "{"y" * 50}",\n]'
    assert render_value([{"a": 1}], 1) == "[\n    {\n      a = 1\n    },\n  ]"


def test_expressions_and_jsonencode() -> None:
    assert render_value(Expr("aws_iam_role.x.name"), 0) == "aws_iam_role.x.name"
    assert render_value(JsonEncode({}), 0) == "jsonencode({})"
    assert render_value(1.5, 0) == "1.5"


def test_unknown_types_and_bad_names_fail() -> None:
    with pytest.raises(TypeError):
        render_value(object(), 0)
    with pytest.raises(ValueError, match="invalid attribute"):
        render_block(Block("b").attr("not valid", 1))


def test_empty_block_and_file_header() -> None:
    assert render_block(Block("lifecycle")) == "lifecycle {}\n"
    assert render_file([Block("a"), Block("b")], "# head") == "# head\n\na {}\n\nb {}\n"
