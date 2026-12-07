"""The model layer: tool-calling chat completions with retries.

Any OpenAI-compatible endpoint works (OpenAI, DeepSeek, vLLM, Ollama, the Manus
sandbox proxy, ...). The agent only needs two capabilities from it: choose a
tool, or write a short piece of text.
"""

from __future__ import annotations

import asyncio
import json
import random
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from hba.config import BrainConfig
from hba.errors import BrainError
from hba.logging_setup import system_logger


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class Decision:
    """What the model wants to do next."""

    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str = ""
    usage: dict[str, int] = field(default_factory=dict)


class Policy(Protocol):
    """Anything that can decide the next action (Brain, or a test script)."""

    async def decide(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Decision: ...


class Brain:
    def __init__(self, config: BrainConfig | None = None, client: Any | None = None) -> None:
        self.config = config or BrainConfig()
        self._client = client
        self.total_tokens = 0
        self.calls = 0
        self.active_model = self.config.model

    def _get_client(self):
        if self._client is None:
            if not self.config.api_key:
                raise BrainError(
                    "No LLM API key configured. Set HBA_LLM_API_KEY (or OPENAI_API_KEY), "
                    "or pass a Policy object for scripted runs."
                )
            from openai import AsyncOpenAI

            self._client = AsyncOpenAI(
                api_key=self.config.api_key,
                base_url=self.config.base_url,
                timeout=self.config.timeout_s,
                max_retries=0,  # retries handled here so they are logged
                organization=self.config.organization or None,
                project=self.config.project or None,
            )
        return self._client

    # ------------------------------------------------------------------ discovery
    async def list_models(self) -> list[dict[str, Any]]:
        """Return the endpoint's model catalog, or [] if it does not expose one."""
        client = self._get_client()
        try:
            page = await client.models.list()
        except Exception as exc:  # noqa: BLE001 - not every gateway implements /models
            system_logger.warning("Model listing unavailable: %s", str(exc)[:200])
            return []

        items = getattr(page, "data", None)
        if items is None:  # async iterator form
            items = [item async for item in page]
        return [self._model_info(item) for item in items]

    @staticmethod
    def _model_info(item: Any) -> dict[str, Any]:
        caps = getattr(item, "capabilities", None) or {}
        if not isinstance(caps, dict):
            caps = getattr(caps, "model_dump", lambda: {})()
        extra = getattr(item, "model_extra", None) or {}
        vision = caps.get("supports_vision", extra.get("capabilities", {}).get("supports_vision"))
        return {
            "id": getattr(item, "id", ""),
            "owned_by": getattr(item, "owned_by", "") or "",
            "supports_vision": bool(vision) if vision is not None else None,
            "context_window": getattr(item, "context_window", None) or extra.get("context_window"),
        }

    async def detect_vision(self) -> bool:
        """Ask the endpoint whether the configured model accepts images."""
        models = await self.list_models()
        for model in models:
            if model["id"] == self.config.model:
                supported = model.get("supports_vision")
                if supported is None:
                    system_logger.info("Catalog has no vision flag for %s; assuming text-only", self.config.model)
                    return False
                return bool(supported)
        system_logger.info("Model %s not in the catalog; assuming text-only", self.config.model)
        return False

    # ------------------------------------------------------------------ calls
    async def decide(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Decision:
        response = await self._chat(messages, tools=tools, tool_choice="auto")
        return self._to_decision(response)

    async def complete(self, messages: list[dict[str, Any]], max_tokens: int | None = None) -> str:
        response = await self._chat(messages, tools=None, max_tokens=max_tokens)
        return self._message_text(response)

    async def summarize(self, text: str, instruction: str = "Summarize this agent history concisely.") -> str:
        """Compress history when the context budget is exceeded."""
        return await self.complete(
            [
                {"role": "system", "content": "You compress agent run logs. Preserve facts, URLs, element ids, "
                                              "errors and decisions. Drop chatter. Max 40 lines."},
                {"role": "user", "content": f"{instruction}\n\n{text}"},
            ],
            max_tokens=700,
        )

    async def _chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: Sequence[dict[str, Any]] | None,
        tool_choice: str | None = None,
        max_tokens: int | None = None,
    ) -> Any:
        client = self._get_client()
        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature,
        }
        if tools:
            payload["tools"] = list(tools)
            payload["tool_choice"] = tool_choice or "auto"
        if self.config.reasoning_effort:
            payload["reasoning_effort"] = self.config.reasoning_effort
        cap = max_tokens or self.config.max_tokens
        return await self._chat_with_fallback(client, payload, cap)

    async def _chat_with_fallback(self, client: Any, payload: dict[str, Any], cap: int) -> Any:
        """Try the primary model, then each fallback, each with its own retries."""
        candidates = [self.config.model] + [m for m in self.config.fallback_models if m != self.config.model]
        failures: list[str] = []
        for model in candidates:
            try:
                response = await self._chat_model(client, payload, cap, model)
                if model != self.active_model:
                    system_logger.info("Switched to model %s", model)
                self.active_model = model
                return response
            except BrainError as exc:
                failures.append(f"{model}: {exc}")
                if model != candidates[-1]:
                    system_logger.warning("Model %s exhausted; trying the next fallback", model)
        raise BrainError("All models failed: " + " | ".join(failures))

    async def _chat_model(self, client: Any, payload: dict[str, Any], cap: int, model: str) -> Any:
        payload["model"] = model
        last_error: Exception | None = None
        for attempt in range(1, self.config.max_retries + 2):
            try:
                self.calls += 1
                return await client.chat.completions.create(**payload, max_completion_tokens=cap)
            except Exception as exc:  # noqa: BLE001 - SDK raises many types
                message = str(exc)
                # Some endpoints only accept the legacy parameter name.
                if "max_completion_tokens" in message and "max_completion_tokens" in payload:
                    payload.pop("max_completion_tokens", None)
                    try:
                        return await client.chat.completions.create(**payload, max_tokens=cap)
                    except Exception as exc2:  # noqa: BLE001
                        last_error = exc2
                        message = str(exc2)
                else:
                    last_error = exc
                transient = any(code in message for code in ("429", "500", "502", "503", "504", "timeout", "Timeout"))
                system_logger.warning("LLM call failed (attempt %d): %s", attempt, message[:300])
                if attempt > self.config.max_retries or not transient:
                    break
                await asyncio.sleep(min(2 ** attempt + random.random(), 20))
        raise BrainError(f"LLM call failed after retries: {last_error}")

    # ------------------------------------------------------------------ parsing
    def _to_decision(self, response: Any) -> Decision:
        if not getattr(response, "choices", None):
            raise BrainError("LLM returned no choices")
        choice = response.choices[0]
        message = choice.message
        calls: list[ToolCall] = []
        for tc in getattr(message, "tool_calls", None) or []:
            raw = tc.function.arguments or "{}"
            try:
                args = json.loads(raw) if isinstance(raw, str) else dict(raw)
            except json.JSONDecodeError as exc:
                raise BrainError(f"Malformed tool arguments for {tc.function.name}: {raw!r}") from exc
            calls.append(ToolCall(id=tc.id, name=tc.function.name, arguments=args))

        usage = {}
        if getattr(response, "usage", None):
            usage = {
                "prompt_tokens": getattr(response.usage, "prompt_tokens", 0) or 0,
                "completion_tokens": getattr(response.usage, "completion_tokens", 0) or 0,
            }
            self.total_tokens += usage["prompt_tokens"] + usage["completion_tokens"]

        return Decision(
            content=message.content or "",
            tool_calls=calls,
            finish_reason=getattr(choice, "finish_reason", "") or "",
            usage=usage,
        )

    @staticmethod
    def _message_text(response: Any) -> str:
        if not getattr(response, "choices", None):
            raise BrainError("LLM returned no choices")
        return response.choices[0].message.content or ""


class ScriptedPolicy:
    """Deterministic policy for tests: replays a list of decisions.

    Accepts either ``Decision`` objects or ``(tool_name, args)`` tuples. The
    optional ``final`` text is returned when the script runs out, so tests can
    assert both tool execution and termination.
    """

    def __init__(self, script: Sequence[Any], final: str = "done") -> None:
        self.script = list(script)
        self.final = final
        self.seen_messages: list[list[dict[str, Any]]] = []
        self.index = 0

    async def decide(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Decision:
        self.seen_messages.append(messages)
        if self.index >= len(self.script):
            return Decision(content=self.final)
        item = self.script[self.index]
        self.index += 1
        if isinstance(item, Decision):
            return item
        name, args = item
        return Decision(tool_calls=[ToolCall(id=f"call_{self.index}", name=name, arguments=args)])
