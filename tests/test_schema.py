"""Structured output validation."""

from __future__ import annotations

import pytest

from hba.schema import validate

SCHEMA = {
    "type": "object",
    "required": ["name", "price"],
    "additionalProperties": False,
    "properties": {
        "name": {"type": "string", "minLength": 2},
        "price": {"type": "number", "minimum": 0},
        "tags": {"type": "array", "items": {"type": "string"}},
        "sku": {"type": "string", "pattern": r"^[A-Z]{2}-\d+$"},
    },
}


def test_valid_payload_has_no_errors():
    assert validate({"name": "Widget", "price": 19, "tags": ["a"], "sku": "AB-12"}, SCHEMA) == []


@pytest.mark.parametrize(
    ("payload", "fragment"),
    [
        ({"name": "Widget"}, "missing required property 'price'"),
        ({"name": "W", "price": 1}, "shorter than 2"),
        ({"name": "Widget", "price": -1}, "below minimum"),
        ({"name": "Widget", "price": "19"}, "expected number"),
        ({"name": "Widget", "price": 1, "extra": 1}, "unexpected property"),
        ({"name": "Widget", "price": 1, "tags": [1]}, "$.tags[0]: expected string"),
        ({"name": "Widget", "price": 1, "sku": "nope"}, "does not match"),
        ({"name": "Widget", "price": True}, "expected number"),
    ],
)
def test_invalid_payloads_report_the_problem(payload, fragment):
    errors = validate(payload, SCHEMA)
    assert any(fragment in error for error in errors), errors


def test_integer_accepts_ints_but_not_bools():
    assert validate(3, {"type": "integer"}) == []
    assert validate(True, {"type": "integer"})


def test_enum_and_nullable_type():
    assert validate("b", {"type": "string", "enum": ["a", "b"]}) == []
    assert validate("c", {"type": "string", "enum": ["a", "b"]})
    assert validate(None, {"type": ["string", "null"]}) == []
