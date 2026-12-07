"""Structured results: finish(data=...) is validated against the schema."""

from __future__ import annotations

import pytest

from hba.agent import Agent
from hba.brain import Decision, ToolCall

SCHEMA = {
    "type": "object",
    "required": ["products", "count"],
    "properties": {
        "products": {"type": "array", "items": {"type": "string"}},
        "count": {"type": "integer", "minimum": 1},
    },
}


@pytest.mark.asyncio
async def test_agent_returns_validated_structured_result(agent_config, site_url):
    config = agent_config.with_overrides()
    config.result_schema = SCHEMA

    class StructuredPolicy:
        def __init__(self):
            self.phase = 0
            self.correction = ""

        async def decide(self, messages, tools):
            self.phase += 1
            if self.phase == 1:
                return Decision(tool_calls=[ToolCall("f", "finish", {
                    "summary": "found them", "success": True,
                    "data": {"products": ["Widget", "Gadget"], "count": 2},
                })])
            raise AssertionError("should have finished on the first try")

    agent = Agent(config, brain=StructuredPolicy())
    result = await agent.run("list products", site_url)
    await agent.aclose()
    assert result.success
    assert result.result == {"products": ["Widget", "Gadget"], "count": 2}
    assert result.to_dict()["result"]["count"] == 2


@pytest.mark.asyncio
async def test_invalid_data_is_rejected_and_the_agent_can_retry(agent_config, site_url):
    config = agent_config.with_overrides()
    config.result_schema = SCHEMA

    class RetryPolicy:
        def __init__(self):
            self.phase = 0
            self.errors: list[str] = []

        async def decide(self, messages, tools):
            self.phase += 1
            if self.phase == 1:
                return Decision(tool_calls=[ToolCall("f1", "finish", {
                    "summary": "oops", "success": True, "data": {"count": 0},
                })])
            if self.phase == 2:
                self.errors.append(messages[-2]["content"])
                return Decision(tool_calls=[ToolCall("f2", "finish", {
                    "summary": "fixed", "success": True, "data": {"products": ["Widget"], "count": 1},
                })])
            raise AssertionError("unexpected extra step")

    policy = RetryPolicy()
    agent = Agent(config, brain=policy)
    result = await agent.run("list products", site_url)
    await agent.aclose()
    assert result.success
    assert "missing required property 'products'" in policy.errors[0]
    assert "below minimum 1" in policy.errors[0]


@pytest.mark.asyncio
async def test_missing_data_with_a_schema_asks_for_it(agent_config, site_url):
    config = agent_config.with_overrides()
    config.result_schema = SCHEMA

    class NoDataPolicy:
        def __init__(self):
            self.phase = 0
            self.message = ""

        async def decide(self, messages, tools):
            self.phase += 1
            if self.phase == 1:
                return Decision(tool_calls=[ToolCall("f", "finish", {"summary": "x", "success": True})])
            self.message = messages[-2]["content"]
            return Decision(tool_calls=[ToolCall("f2", "finish", {
                "summary": "x", "success": True, "data": {"products": ["a"], "count": 1},
            })])

    policy = NoDataPolicy()
    agent = Agent(config, brain=policy)
    result = await agent.run("x", site_url)
    await agent.aclose()
    assert result.success
    assert "call finish again with a 'data' object" in policy.message
