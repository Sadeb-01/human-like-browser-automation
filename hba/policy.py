"""Approval policy engine.

SafetyConfig.confirm_tools is a blunt instrument: it asks for confirmation on a
whole tool. Real deployments need finer rules — "never click anything labelled
Delete", "always ask before submitting on bank.example.com", "allow navigation
to docs.example.com without asking". Rules are evaluated top to bottom and the
first match wins; the default decision applies when nothing matches.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ACTIONS = {"allow", "deny", "approve"}


@dataclass(frozen=True)
class Rule:
    action: str  # allow | deny | approve
    tool: str | None = None  # tool name, or "*"/None for any
    element: str | None = None  # regex over "role name" of the target element
    url: str | None = None  # regex over the current page URL
    reason: str = ""

    def __post_init__(self) -> None:
        if self.action not in ACTIONS:
            raise ValueError(f"Rule action must be one of {sorted(ACTIONS)}, got {self.action!r}")
        for pattern in (self.element, self.url):
            if pattern:
                re.compile(pattern)  # fail fast on a bad regex

    def matches(self, tool: str, element_name: str | None, url: str | None) -> bool:
        if self.tool and self.tool != "*" and self.tool != tool:
            return False
        if self.element and not (element_name and re.search(self.element, element_name, re.IGNORECASE)):
            return False
        if self.url and not (url and re.search(self.url, url, re.IGNORECASE)):
            return False
        return True


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str
    rule: Rule | None = None

    @property
    def allowed(self) -> bool:
        return self.action != "deny"

    @property
    def needs_approval(self) -> bool:
        return self.action == "approve"


class ApprovalPolicy:
    """Ordered rules with a default decision."""

    def __init__(self, rules: list[Rule] | None = None, default: str = "allow") -> None:
        if default not in {"allow", "approve"}:
            raise ValueError("default must be 'allow' or 'approve'")
        self.rules = list(rules or [])
        self.default = default

    def evaluate(
        self, tool: str, element_name: str | None = None, url: str | None = None
    ) -> Decision:
        for rule in self.rules:
            if rule.matches(tool, element_name, url):
                return Decision(rule.action, rule.reason or f"rule: {rule.action}", rule)
        return Decision(self.default, f"default: {self.default}")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ApprovalPolicy:
        rules = [Rule(**{k: r.get(k) for k in ("action", "tool", "element", "url", "reason")})
                 for r in data.get("rules", [])]
        return cls(rules, default=data.get("default", "allow"))

    @classmethod
    def from_file(cls, path: Path | str) -> ApprovalPolicy:
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    def describe(self) -> str:
        lines = [f"default: {self.default}"]
        for rule in self.rules:
            parts = [rule.action]
            if rule.tool:
                parts.append(f"tool={rule.tool}")
            if rule.element:
                parts.append(f"element~/{rule.element}/")
            if rule.url:
                parts.append(f"url~/{rule.url}/")
            lines.append("  " + " ".join(parts) + (f"  # {rule.reason}" if rule.reason else ""))
        return "\n".join(lines)


def build_policy(spec: dict[str, Any] | str | None) -> ApprovalPolicy:
    """Build from an inline dict, a JSON file path, or nothing."""
    if spec is None:
        return ApprovalPolicy()
    if isinstance(spec, (str, Path)):
        return ApprovalPolicy.from_file(spec)
    return ApprovalPolicy.from_dict(spec)
