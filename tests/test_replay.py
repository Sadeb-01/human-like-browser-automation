"""Trace loading, element re-resolution and end-to-end replay."""

from __future__ import annotations

import json
import re

import pytest

from hba.agent import Agent
from hba.brain import Decision, ToolCall
from hba.browser import BrowserSession
from hba.replay import load_trace, replay, resolve_element


def element_id(snapshot_text: str, needle: str) -> int:
    for line in snapshot_text.splitlines():
        if needle.lower() in line.lower():
            match = re.match(r"\s*\[(\d+)\]", line)
            if match:
                return int(match.group(1))
    raise AssertionError(f"{needle!r} not found")


def _write_trace(path, calls):
    path.write_text("\n".join(json.dumps({"step": i + 1, "tool_calls": [c]}) for i, c in enumerate(calls)))


def test_load_trace_skips_control_calls(tmp_path):
    path = tmp_path / "trace.jsonl"
    _write_trace(path, [
        {"name": "click", "args": {"element_id": 1}, "element": {"role": "link", "name": "Home"}},
        {"name": "finish", "args": {"summary": "done"}},
        {"name": "ask_human", "args": {"question": "?"}},
    ])
    calls = load_trace(path)
    assert [c.name for c in calls] == ["click"]


@pytest.mark.asyncio
async def test_resolve_element_exact_fuzzy_and_missing(agent_config, site_url):
    browser = BrowserSession(agent_config.browser)
    await browser.start()
    try:
        await browser.goto(site_url)
        snapshot = await browser.snapshot()
        table = next(e for e in snapshot.elements if "Products" in e.name)
        assert resolve_element(snapshot, {"role": table.role, "name": table.name}) == table.id
        assert resolve_element(snapshot, {"role": table.role, "name": "Products tble"}) == table.id
        assert resolve_element(snapshot, {"role": "textbox", "name": "Nothing like this"}) is None
    finally:
        await browser.close()


@pytest.mark.asyncio
async def test_record_then_replay(agent_config, site_url):
    class ClickTable:
        phase = 0

        async def decide(self, messages, tools):
            self.phase += 1
            if self.phase == 1:
                return Decision(tool_calls=[ToolCall("c", "click",
                                                     {"element_id": element_id(messages[-1]["content"], "Products table")})])
            return Decision(tool_calls=[ToolCall("f", "finish", {"summary": "opened", "success": True})])

    agent = Agent(agent_config, brain=ClickTable())
    result = await agent.run("open the table", site_url)
    await agent.aclose()
    assert result.success

    report = await replay(result.run_dir / "trace.jsonl", agent_config, start_url=site_url)
    assert report.failed == 0, report.errors
    assert report.executed == 1
    assert report.final_url.endswith("/table")
