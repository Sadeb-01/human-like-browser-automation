"""Parallel fan-out: one independent browser per task, bounded concurrency.

Each task gets its own Agent and therefore its own browser process and context,
which is the only isolation that is actually safe: shared contexts leak cookies,
local storage and focus between tasks.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

from hba.agent import Agent, RunResult
from hba.config import AgentConfig
from hba.logging_setup import system_logger
from hba.tools import HumanHook


@dataclass
class FanoutItem:
    goal: str
    start_url: str | None = None
    label: str = ""

    def __post_init__(self) -> None:
        self.label = self.label or self.goal[:60]


async def run_many(
    items: Sequence[FanoutItem | str],
    config: AgentConfig | None = None,
    *,
    concurrency: int = 3,
    human: HumanHook | None = None,
    confirm: Callable[[str, dict], Awaitable[bool]] | None = None,
    on_result: Callable[[int, RunResult], None] | None = None,
    agent_factory: Callable[[], Agent] | None = None,
) -> list[RunResult]:
    """Run every item and return results in input order."""
    normalized = [item if isinstance(item, FanoutItem) else FanoutItem(str(item)) for item in items]
    if not normalized:
        return []
    limit = max(1, min(concurrency, len(normalized)))
    semaphore = asyncio.Semaphore(limit)
    results: list[RunResult | None] = [None] * len(normalized)

    async def one(index: int, item: FanoutItem) -> None:
        async with semaphore:
            system_logger.info("Fan-out %d/%d starting: %s", index + 1, len(normalized), item.label)
            agent = agent_factory() if agent_factory is not None else Agent(config, human=human, confirm=confirm)
            try:
                result = await agent.run(item.goal, item.start_url)
            except Exception as exc:  # noqa: BLE001 - one failed branch must not cancel the others
                result = RunResult(
                    task_id="", success=False, summary=f"{type(exc).__name__}: {exc}",
                    steps=0, duration_s=0.0, error=str(exc),
                )
            finally:
                await agent.aclose()
            results[index] = result
            if on_result is not None:
                on_result(index, result)

    await asyncio.gather(*(one(i, item) for i, item in enumerate(normalized)))
    return [r for r in results if r is not None]


def summarize(results: Sequence[RunResult]) -> dict[str, Any]:
    return {
        "total": len(results),
        "succeeded": sum(1 for r in results if r.success),
        "failed": sum(1 for r in results if not r.success),
        "results": [r.to_dict() for r in results],
    }
