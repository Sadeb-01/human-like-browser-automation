"""Approval policy rules."""

from __future__ import annotations

import json
import re

import pytest

from hba.policy import ApprovalPolicy, Rule, build_policy


def test_first_matching_rule_wins():
    policy = ApprovalPolicy([
        Rule("deny", element=r"Delete", reason="never delete"),
        Rule("approve", url=r"bank\.example\.com"),
    ])
    assert policy.evaluate("click", "button Delete account").action == "deny"
    assert policy.evaluate("click", "button Pay", "https://bank.example.com/x").action == "approve"
    assert policy.evaluate("click", "button Next", "https://shop.example.com").action == "allow"


def test_default_approve_requires_confirmation_for_everything():
    policy = ApprovalPolicy(default="approve")
    decision = policy.evaluate("click", "button Next")
    assert decision.needs_approval and decision.allowed


def test_tool_and_wildcard_scoping():
    policy = ApprovalPolicy([Rule("deny", tool="run_js"), Rule("approve", tool="*", url="admin")])
    assert not policy.evaluate("run_js").allowed
    assert policy.evaluate("navigate", url="https://x/admin").needs_approval


def test_rules_are_case_insensitive():
    policy = ApprovalPolicy([Rule("deny", element="delete")])
    assert not policy.evaluate("click", "button DELETE").allowed


def test_invalid_rule_is_rejected_early():
    with pytest.raises(ValueError):
        Rule("maybe")
    with pytest.raises(re.error):
        Rule("deny", element="(unclosed")


def test_from_dict_file_and_describe(tmp_path):
    path = tmp_path / "policy.json"
    path.write_text(json.dumps({
        "default": "allow",
        "rules": [{"action": "approve", "tool": "click", "element": "pay", "reason": "money"}],
    }))
    policy = build_policy(str(path))
    assert policy.evaluate("click", "button Pay now").needs_approval
    assert "pay" in policy.describe()
    inline = build_policy({"rules": [{"action": "deny", "url": "ads"}]})
    assert not inline.evaluate("navigate", url="https://ads.example").allowed
    assert build_policy(None).evaluate("click").action == "allow"


@pytest.mark.asyncio
async def test_policy_blocks_and_approves_tools_at_runtime(agent_config, site_url):
    from hba.browser import BrowserSession
    from hba.memory import Memory
    from hba.safety import SafetyGuard
    from hba.skills import SkillRegistry
    from hba.tools import ToolExecutor

    confirmations: list[str] = []

    async def confirm(tool, args):
        confirmations.append(tool)
        return False

    policy = ApprovalPolicy([
        Rule("deny", element="Sign in", reason="no logins in this test"),
        Rule("approve", element="Show alert", reason="alerts need a human"),
    ])
    browser = BrowserSession(agent_config.browser)
    memory = Memory(agent_config.memory)
    executor = ToolExecutor(
        browser, memory, SkillRegistry(agent_config.memory.skills_dir, memory),
        SafetyGuard(agent_config.safety, confirm=confirm), "t", policy=policy,
    )
    await browser.start()
    try:
        await browser.goto(site_url)
        executor.snapshot = await browser.snapshot()
        signin = next(e for e in executor.snapshot.elements if e.name == "Sign in")
        alert = next(e for e in executor.snapshot.elements if e.name == "Show alert")
        blocked = await executor.execute("click", {"element_id": signin.id})
        assert not blocked.ok and "approval policy" in blocked.text
        denied = await executor.execute("click", {"element_id": alert.id})
        assert not denied.ok and "denied" in denied.text
        assert confirmations == ["click"]
    finally:
        await browser.close()
        memory.close()
