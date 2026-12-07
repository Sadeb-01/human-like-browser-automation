"""Human-like browser automation: an autonomous browser agent.

The public surface is intentionally small:

    from hba import Agent, AgentConfig, Memory, Brain, BrowserSession

    agent = Agent(AgentConfig(), brain=Brain(...))
    result = await agent.run("Find the price of the Pro plan", start_url="https://example.com")
"""

from hba.agent import Agent, RunResult
from hba.brain import Brain
from hba.browser import BrowserSession
from hba.config import AgentConfig
from hba.memory import Memory
from hba.skills import Skill, SkillRegistry

__version__ = "1.0.0"

__all__ = [
    "Agent",
    "AgentConfig",
    "Brain",
    "BrowserSession",
    "Memory",
    "RunResult",
    "Skill",
    "SkillRegistry",
    "__version__",
]
