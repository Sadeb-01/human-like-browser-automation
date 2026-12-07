"""Parallel fan-out plumbing."""

from __future__ import annotations

import pytest

from hba.agent import Agent
from hba.brain import Decision, ToolCall
from hba.fanout import FanoutItem, run_many, summarize


def _finishing_agent(config, text):
    class P:
        async def decide(self, messages, tools):
            return Decision(tool_calls=[ToolCall("f", "finish", {"summary": text, "success": True})])

    return Agent(config, brain=P())


@pytest.mark.asyncio
async def test_empty_fanout_returns_nothing(agent_config):
    assert await run_many([], agent_config) == []


@pytest.mark.asyncio
async def test_results_keep_input_order_and_bounded_concurrency(agent_config, site_url):
    texts = [f"result {i}" for i in range(4)]
    seen: list[int] = []

    def factory_for(index: int):
        return lambda: _finishing_agent(agent_config, texts[index])

    # run_many uses one factory for all items, so wrap it to hand out per-index agents
    class PerIndex:
        def __init__(self):
            self.count = 0

        def __call__(self):
            agent = _finishing_agent(agent_config, texts[self.count])
            self.count += 1
            return agent

    items = [FanoutItem(f"goal {i}", site_url) for i in range(4)]
    results = await run_many(
        items, agent_config, concurrency=2,
        on_result=lambda i, r: seen.append(i),
        agent_factory=PerIndex(),
    )
    assert len(results) == 4
    assert sorted(r.summary for r in results) == sorted(texts)
    assert sorted(seen) == [0, 1, 2, 3]
    payload = summarize(results)
    assert payload["succeeded"] == 4 and payload["failed"] == 0


@pytest.mark.asyncio
async def test_one_failing_branch_does_not_cancel_the_others(agent_config):
    class Boom:
        async def decide(self, messages, tools):
            raise RuntimeError("model exploded")

    class Ok:
        async def decide(self, messages, tools):
            return Decision(tool_calls=[ToolCall("f", "finish", {"summary": "ok", "success": True})])

    calls = {"n": 0}

    def factory():
        calls["n"] += 1
        return Agent(agent_config, brain=Boom() if calls["n"] == 1 else Ok())

    results = await run_many(["a", "b"], agent_config, agent_factory=factory)
    assert len(results) == 2
    assert sorted(r.success for r in results) == [False, True]
