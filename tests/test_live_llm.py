"""Live-model smoke test.

Skipped by default. Enable with a real endpoint:

    HBA_LIVE_LLM=1 HBA_LLM_API_KEY=... HBA_LLM_MODEL=... pytest -m llm

It costs a few thousand tokens, so it is not part of CI.
"""

import os

import pytest

from hba.agent import Agent
from hba.config import BrainConfig

pytestmark = [
    pytest.mark.llm,
    pytest.mark.skipif(
        os.getenv("HBA_LIVE_LLM") != "1" or not (os.getenv("HBA_LLM_API_KEY") or os.getenv("OPENAI_API_KEY")),
        reason="set HBA_LIVE_LLM=1 and an API key to run the live test",
    ),
]


@pytest.mark.asyncio
async def test_agent_logs_in_with_a_real_model(agent_config, site_url):
    agent_config.brain = BrainConfig.from_env()
    agent_config.max_steps = 10
    agent = Agent(agent_config)
    result = await agent.run(
        "Log in with email buyer@example.com and password hunter2, then report the welcome message.",
        site_url,
    )
    assert result.success, result.summary
    assert "buyer@example.com" in result.summary
    tools = [s["tool"] for s in agent.memory.get_steps(result.task_id)]
    assert "type_text" in tools and "finish" in tools
    await agent.aclose()
