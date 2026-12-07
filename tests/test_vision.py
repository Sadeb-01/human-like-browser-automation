from types import SimpleNamespace

import pytest

from hba.agent import Agent
from hba.brain import Brain, Decision
from hba.browser import BrowserSession
from hba.config import BrainConfig


class ModelListClient:
    def __init__(self, models):
        self._models = models
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs):  # pragma: no cover - not used
        raise AssertionError("chat should not be called")

    @property
    def models(self):
        return SimpleNamespace(list=self._list)

    async def _list(self):
        return SimpleNamespace(data=[
            SimpleNamespace(id=m["id"], owned_by="test", capabilities=m.get("capabilities", {}),
                            model_extra={"context_window": 128000})
            for m in self._models
        ])


@pytest.mark.asyncio
async def test_list_models_reads_capabilities():
    client = ModelListClient([
        {"id": "vision-model", "capabilities": {"supports_vision": True}},
        {"id": "text-model", "capabilities": {"supports_vision": False}},
    ])
    brain = Brain(BrainConfig(api_key="k", model="vision-model"), client=client)
    models = await brain.list_models()
    assert [m["id"] for m in models] == ["vision-model", "text-model"]
    assert models[0]["supports_vision"] is True
    assert models[0]["context_window"] == 128000


@pytest.mark.asyncio
async def test_detect_vision_matches_configured_model():
    client = ModelListClient([{"id": "vision-model", "capabilities": {"supports_vision": True}}])
    brain = Brain(BrainConfig(api_key="k", model="vision-model"), client=client)
    assert await brain.detect_vision() is True


@pytest.mark.asyncio
async def test_detect_vision_unknown_model_is_text_only():
    client = ModelListClient([{"id": "other", "capabilities": {"supports_vision": True}}])
    brain = Brain(BrainConfig(api_key="k", model="vision-model"), client=client)
    assert await brain.detect_vision() is False


@pytest.mark.asyncio
async def test_detect_vision_survives_missing_endpoint():
    class Broken:
        @property
        def models(self):
            return SimpleNamespace(list=self._list)

        async def _list(self):
            raise RuntimeError("404 not found")

        chat = SimpleNamespace(completions=SimpleNamespace(create=None))

    brain = Brain(BrainConfig(api_key="k", model="m"), client=Broken())
    assert await brain.list_models() == []
    assert await brain.detect_vision() is False


@pytest.mark.asyncio
async def test_screenshot_bytes_are_jpeg(browser_config, site_url):
    browser = BrowserSession(browser_config)
    await browser.start()
    try:
        await browser.goto(site_url)
        data = await browser.screenshot_bytes(quality=60)
        assert data[:2] == b"\xff\xd8", "expected JPEG magic bytes"
        assert len(data) > 1000
    finally:
        await browser.close()


class CapturingPolicy:
    def __init__(self):
        self.messages = None

    async def decide(self, messages, tools):
        self.messages = messages
        return Decision(tool_calls=[])


@pytest.mark.asyncio
async def test_agent_attaches_image_when_vision_is_on(agent_config, site_url):
    agent_config.brain.supports_vision = True
    policy = CapturingPolicy()
    agent = Agent(agent_config, brain=policy)
    await agent.run("look at the page", site_url)
    content = policy.messages[-1]["content"]
    assert isinstance(content, list)
    assert content[0]["type"] == "text"
    assert content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    await agent.aclose()


@pytest.mark.asyncio
async def test_agent_sends_text_only_without_vision(agent_config, site_url):
    agent_config.brain.supports_vision = False
    policy = CapturingPolicy()
    agent = Agent(agent_config, brain=policy)
    await agent.run("look at the page", site_url)
    assert isinstance(policy.messages[-1]["content"], str)
    await agent.aclose()


@pytest.mark.asyncio
async def test_auto_vision_uses_endpoint_catalog(agent_config, site_url):
    agent_config.brain.supports_vision = None
    client = ModelListClient([{"id": agent_config.brain.model, "capabilities": {"supports_vision": True}}])
    brain = Brain(agent_config.brain, client=client)
    policy = CapturingPolicy()
    agent = Agent(agent_config, brain=brain)
    agent.brain = brain
    # the policy must still drive decisions; wrap the brain's capability probe only
    agent.brain = policy  # type: ignore[assignment]
    agent._resolve_vision = lambda: brain.detect_vision()  # type: ignore[method-assign]
    await agent.run("look at the page", site_url)
    content = policy.messages[-1]["content"]
    assert isinstance(content, list) and content[1]["type"] == "image_url"
    await agent.aclose()
