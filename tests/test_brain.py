import json
from types import SimpleNamespace

import pytest

from hba.brain import Brain, Decision, ScriptedPolicy, ToolCall
from hba.config import BrainConfig
from hba.errors import BrainError


def fake_response(content=None, tool_calls=None, finish_reason="stop"):
    message = SimpleNamespace(content=content, tool_calls=tool_calls or [])
    usage = SimpleNamespace(prompt_tokens=10, completion_tokens=5)
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=finish_reason)], usage=usage)


def tool_call(name, args):
    return SimpleNamespace(id=f"call_{name}", function=SimpleNamespace(name=name, arguments=json.dumps(args)))


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs):
        self.requests.append(kwargs)
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


@pytest.mark.asyncio
async def test_decide_parses_tool_calls():
    client = FakeClient([fake_response(tool_calls=[tool_call("click", {"element_id": 3})])])
    brain = Brain(BrainConfig(api_key="k", model="m"), client=client)
    decision = await brain.decide([{"role": "user", "content": "hi"}], tools=[])
    assert decision.tool_calls == [ToolCall(id="call_click", name="click", arguments={"element_id": 3})]
    assert brain.total_tokens == 15


@pytest.mark.asyncio
async def test_decide_returns_text_when_no_tools():
    client = FakeClient([fake_response(content="All done")])
    brain = Brain(BrainConfig(api_key="k"), client=client)
    decision = await brain.decide([{"role": "user", "content": "hi"}], tools=[])
    assert decision.content == "All done"
    assert decision.tool_calls == []


@pytest.mark.asyncio
async def test_malformed_arguments_raise():
    bad = SimpleNamespace(id="x", function=SimpleNamespace(name="click", arguments="{not json"))
    client = FakeClient([fake_response(tool_calls=[bad])])
    brain = Brain(BrainConfig(api_key="k"), client=client)
    with pytest.raises(BrainError, match="Malformed"):
        await brain.decide([{"role": "user", "content": "hi"}], tools=[])


@pytest.mark.asyncio
async def test_missing_key_raises_before_request():
    brain = Brain(BrainConfig(api_key=None))
    with pytest.raises(BrainError, match="API key"):
        await brain.decide([{"role": "user", "content": "hi"}], tools=[])


@pytest.mark.asyncio
async def test_retries_transient_errors():
    client = FakeClient([RuntimeError("429 rate limit"), fake_response(content="ok")])
    brain = Brain(BrainConfig(api_key="k", max_retries=2), client=client)
    assert await brain.complete([{"role": "user", "content": "x"}]) == "ok"
    assert len(client.requests) == 2


@pytest.mark.asyncio
async def test_gives_up_after_retries():
    client = FakeClient([RuntimeError("429"), RuntimeError("429"), RuntimeError("429")])
    brain = Brain(BrainConfig(api_key="k", max_retries=1), client=client)
    with pytest.raises(BrainError):
        await brain.complete([{"role": "user", "content": "x"}])


@pytest.mark.asyncio
async def test_scripted_policy_replays_and_finishes():
    policy = ScriptedPolicy([("click", {"element_id": 1})], final="finished")
    first = await policy.decide([], [])
    second = await policy.decide([], [])
    assert first.tool_calls[0].name == "click"
    assert second.content == "finished"
    assert isinstance(second, Decision)


def _response(text: str = "hello"):
    from types import SimpleNamespace

    message = SimpleNamespace(content=text, tool_calls=[])
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")], usage=None)


@pytest.mark.asyncio
async def test_fallback_chain_switches_models():
    from types import SimpleNamespace

    from hba.config import BrainConfig

    class Completions:
        def __init__(self):
            self.seen = []

        async def create(self, **kwargs):
            self.seen.append(kwargs["model"])
            if kwargs["model"] == "primary":
                raise RuntimeError("503 service unavailable")
            return _response("from fallback")

    completions = Completions()
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    config = BrainConfig(model="primary", fallback_models=["secondary", "primary"], max_retries=0)
    brain = Brain(config, client=client)
    decision = await brain.decide([{"role": "user", "content": "hi"}], [])
    assert decision.content == "from fallback"
    assert completions.seen == ["primary", "secondary"]
    assert brain.active_model == "secondary"


@pytest.mark.asyncio
async def test_all_models_failing_raises_brain_error():
    from types import SimpleNamespace

    from hba.config import BrainConfig
    from hba.errors import BrainError

    class Completions:
        async def create(self, **kwargs):
            raise RuntimeError("401 invalid key")

    client = SimpleNamespace(chat=SimpleNamespace(completions=Completions()))
    brain = Brain(BrainConfig(model="a", fallback_models=["b"], max_retries=0), client=client)
    with pytest.raises(BrainError, match="All models failed"):
        await brain.decide([{"role": "user", "content": "hi"}], [])
