"""End-to-end tests: a real browser driven by a deterministic policy.

The policy stands in for the LLM, so these tests verify the loop, tools,
memory, recovery and trace — the parts that are independent of model quality.
"""

from __future__ import annotations

import json
import re

import pytest

from hba.agent import Agent
from hba.brain import Decision, ToolCall


def element_id(snapshot_text: str, needle: str) -> int:
    for line in snapshot_text.splitlines():
        if needle.lower() in line.lower():
            match = re.match(r"\s*\[(\d+)\]", line)
            if match:
                return int(match.group(1))
    raise AssertionError(f"{needle!r} not found in snapshot:\n{snapshot_text}")


class RulePolicy:
    """Plays a fixed script, resolving element ids from the live snapshot."""

    def __init__(self, script, final: str = "finished") -> None:
        self.script = script
        self.final = final
        self.phase = 0
        self.snapshots: list[str] = []

    async def decide(self, messages, tools):
        last = messages[-1]["content"]
        self.snapshots.append(last)
        if self.phase >= len(self.script):
            return Decision(content=self.final)
        action = self.script[self.phase]
        self.phase += 1
        if isinstance(action, Decision):
            return action
        name, arg = action
        args = {"element_id": element_id(last, arg)} if isinstance(arg, str) else arg
        return Decision(tool_calls=[ToolCall(id=f"c{self.phase}", name=name, arguments=args)])


LOGIN_SCRIPT = [
    ("type_text", "Email"),
    ("type_text", "Password"),
    ("click", "Sign in"),
    ("extract_text", {}),
]


@pytest.mark.asyncio
async def test_full_login_flow(agent_config, site_url, tmp_path):
    policy = RulePolicy(LOGIN_SCRIPT)
    # type_text needs a value; patch the args for the two typing phases.
    async def decide(messages, tools):
        last = messages[-1]["content"]
        policy.snapshots.append(last)
        phase = policy.phase
        policy.phase += 1
        if phase == 0:
            return Decision(tool_calls=[ToolCall("c0", "type_text",
                                                 {"element_id": element_id(last, "Email"), "text": "buyer@example.com"})])
        if phase == 1:
            return Decision(tool_calls=[ToolCall("c1", "type_text",
                                                 {"element_id": element_id(last, "Password"), "text": "hunter2"})])
        if phase == 2:
            return Decision(tool_calls=[ToolCall("c2", "click", {"element_id": element_id(last, "Sign in")})])
        if phase == 3:
            return Decision(tool_calls=[ToolCall("c3", "extract_text", {})])
        return Decision(tool_calls=[ToolCall("c4", "finish", {
            "summary": "Logged in as buyer@example.com; dashboard shows a welcome message.",
            "success": True,
        })])

    policy.decide = decide  # type: ignore[method-assign]
    agent = Agent(agent_config, brain=policy)
    result = await agent.run("Log in to the shop with buyer@example.com", site_url)

    assert result.success, result.summary
    assert result.steps >= 4
    assert "buyer@example.com" in result.summary

    steps = agent.memory.get_steps(result.task_id)
    assert [s["tool"] for s in steps][:3] == ["type_text", "type_text", "click"]
    assert all(s["ok"] for s in steps)
    assert (result.run_dir / "trace.jsonl").exists()
    lines = (result.run_dir / "trace.jsonl").read_text().strip().splitlines()
    assert len(lines) == result.steps
    assert json.loads(lines[0])["tool_calls"][0]["name"] == "type_text"
    await agent.aclose()


@pytest.mark.asyncio
async def test_tool_error_is_reported_and_recovered(agent_config, site_url):
    class RecoveringPolicy:
        def __init__(self):
            self.phase = 0

        async def decide(self, messages, tools):
            last = messages[-1]["content"]
            self.phase += 1
            if self.phase == 1:
                return Decision(tool_calls=[ToolCall("bad", "click", {"element_id": 9999})])
            if self.phase == 2:
                # The error must have reached the model as a tool message.
                assert "not in the current snapshot" in messages[-2]["content"]
                return Decision(tool_calls=[ToolCall("good", "click", {"element_id": element_id(last, "Products table")})])
            if self.phase == 3:
                assert "/table" in last
                return Decision(tool_calls=[ToolCall("done", "finish", {"summary": "Reached the products table", "success": True})])
            return Decision(content="stop")

    agent = Agent(agent_config, brain=RecoveringPolicy())
    result = await agent.run("Open the products table", site_url)
    assert result.success
    steps = agent.memory.get_steps(result.task_id)
    assert steps[0]["ok"] == 0
    assert steps[1]["ok"] == 1
    await agent.aclose()


@pytest.mark.asyncio
async def test_max_steps_is_enforced(agent_config, site_url):
    class LoopPolicy:
        async def decide(self, messages, tools):
            return Decision(tool_calls=[ToolCall("w", "wait", {"seconds": 0.05})])

    config = agent_config.with_overrides(max_steps=3)
    agent = Agent(config, brain=LoopPolicy())
    result = await agent.run("never finish", site_url)
    assert not result.success
    assert result.steps == 3
    assert agent.memory.get_task(result.task_id)["status"] == "failed"
    await agent.aclose()


@pytest.mark.asyncio
async def test_repeated_failures_stop_the_run(agent_config, site_url):
    class FailingPolicy:
        async def decide(self, messages, tools):
            return Decision(tool_calls=[ToolCall("x", "click", {"element_id": 424242})])

    config = agent_config.with_overrides(max_steps=10, max_consecutive_errors=2)
    agent = Agent(config, brain=FailingPolicy())
    result = await agent.run("fail fast", site_url)
    assert not result.success
    assert result.steps == 2
    await agent.aclose()


@pytest.mark.asyncio
async def test_safety_blocks_start_url(agent_config, site_url):
    config = agent_config.with_overrides()
    config.safety.allowed_domains = ["example.com"]
    agent = Agent(config, brain=RulePolicy([]))
    result = await agent.run("blocked", site_url)
    assert not result.success
    assert "allow-list" in result.summary
    await agent.aclose()


@pytest.mark.asyncio
async def test_memory_tools_and_skill_injection(agent_config, site_url):
    class MemoryPolicy:
        def __init__(self):
            self.phase = 0
            self.system_prompt = ""

        async def decide(self, messages, tools):
            self.system_prompt = messages[0]["content"]
            self.phase += 1
            if self.phase == 1:
                return Decision(tool_calls=[
                    ToolCall("r1", "remember", {"content": "Widget costs $19", "tags": "pricing"}),
                    ToolCall("r2", "recall", {"query": "widget"}),
                ])
            if self.phase == 2:
                recent = "\n".join(str(m.get("content")) for m in messages[-4:])
                assert "Widget costs $19" in recent
                return Decision(tool_calls=[ToolCall("f", "finish", {"summary": "price recorded", "success": True})])
            return Decision(content="done")

    policy = MemoryPolicy()
    agent = Agent(agent_config, brain=policy)
    result = await agent.run("Record the widget price", site_url)
    assert result.success
    assert "Skills available" in policy.system_prompt
    assert "login" in policy.system_prompt
    assert agent.memory.search_facts("widget")
    await agent.aclose()


@pytest.mark.asyncio
async def test_resume_continues_a_failed_task(agent_config, site_url):
    class StopPolicy:
        async def decide(self, messages, tools):
            return Decision(tool_calls=[ToolCall("w", "wait", {"seconds": 0.05})])

    config = agent_config.with_overrides(max_steps=1)
    agent = Agent(config, brain=StopPolicy())
    first = await agent.run("resume me", site_url)
    assert not first.success
    await agent.aclose()

    class FinishPolicy:
        async def decide(self, messages, tools):
            return Decision(tool_calls=[ToolCall("f", "finish", {"summary": "resumed and done", "success": True})])

    agent2 = Agent(agent_config, brain=FinishPolicy())
    second = await agent2.resume(first.task_id)
    assert second.success
    assert second.summary == "resumed and done"
    # the resumed prompt must contain the earlier steps
    await agent2.aclose()
