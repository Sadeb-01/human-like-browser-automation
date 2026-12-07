"""Record and replay.

Every run already writes trace.jsonl. Replay re-executes those tool calls
against a fresh browser. Element ids are positional, so they are re-resolved by
role and accessible name — the same way a human would find "the Sign in button"
again rather than "the 14th element".
"""

from __future__ import annotations

import difflib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hba.browser import BrowserSession, Snapshot
from hba.config import AgentConfig
from hba.errors import HBAError
from hba.logging_setup import system_logger
from hba.safety import SafetyGuard
from hba.secrets import build_store
from hba.tools import ToolExecutor


@dataclass
class RecordedCall:
    step: int
    name: str
    args: dict[str, Any]
    element: dict[str, str] | None = None


@dataclass
class ReplayReport:
    executed: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)
    final_url: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "executed": self.executed,
            "failed": self.failed,
            "errors": self.errors,
            "final_url": self.final_url,
        }


def load_trace(path: Path | str) -> list[RecordedCall]:
    """Read tool calls from a trace.jsonl file, skipping control-flow calls."""
    calls: list[RecordedCall] = []
    # Memory/planning tools change state but not the page; replaying them would
    # duplicate facts and plans without moving the task forward.
    skip = {"finish", "ask_human", "remember", "recall", "update_plan", "use_skill", "create_skill"}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        entry = json.loads(line)
        for call in entry.get("tool_calls", []):
            if call.get("name") in skip:
                continue
            calls.append(
                RecordedCall(
                    step=int(entry.get("step", 0)),
                    name=call["name"],
                    args=dict(call.get("args") or {}),
                    element=call.get("element"),
                )
            )
    return calls


def resolve_element(snapshot: Snapshot, ref: dict[str, str]) -> int | None:
    """Find the element that best matches a recorded role/name pair."""
    role, name = ref.get("role", ""), ref.get("name", "")
    candidates = [e for e in snapshot.elements if e.role == role]
    for element in candidates:
        if element.name == name:
            return element.id
    if name:
        scored = [(difflib.SequenceMatcher(None, name, e.name).ratio(), e) for e in candidates]
        scored = [(score, e) for score, e in scored if score >= 0.6]
        if scored:
            return max(scored, key=lambda pair: pair[0])[1].id
    if len(candidates) == 1:
        return candidates[0].id
    return None


async def replay(
    trace_path: Path | str,
    config: AgentConfig | None = None,
    *,
    start_url: str | None = None,
    browser: BrowserSession | None = None,
    max_steps: int | None = None,
) -> ReplayReport:
    config = config or AgentConfig()
    calls = load_trace(trace_path)
    if max_steps is not None:
        calls = calls[:max_steps]
    report = ReplayReport()
    session = browser or BrowserSession(config.browser)
    owns = browser is None
    safety = SafetyGuard(config.safety)
    try:
        secrets = build_store(config.secrets_provider, file=config.secrets_file, prefix=config.secrets_prefix)
    except HBAError:
        secrets = None
    executor = ToolExecutor(
        session, memory=None, skills=None, safety=safety, task_id="replay",  # type: ignore[arg-type]
        secrets=secrets,
    )
    await session.start()
    try:
        if start_url:
            await session.goto(safety.check_url(start_url))
        for call in calls:
            args = dict(call.args)
            if call.element is not None and "element_id" in args:
                snapshot = await session.snapshot()
                executor.snapshot = snapshot
                resolved = resolve_element(snapshot, call.element)
                if resolved is None:
                    message = f"step {call.step}: could not find {call.element['role']} {call.element['name']!r}"
                    report.errors.append(message)
                    report.failed += 1
                    system_logger.warning(message)
                    continue
                args["element_id"] = resolved
            elif "element_id" in args:
                executor.snapshot = await session.snapshot()
            observation = await executor.execute(call.name, args)
            if observation.ok:
                report.executed += 1
            else:
                report.failed += 1
                report.errors.append(f"step {call.step} {call.name}: {observation.text[:200]}")
                if call.name == "navigate":
                    break
        report.final_url = getattr(session.page, "url", "")
    except HBAError as exc:
        report.errors.append(str(exc))
        report.failed += 1
    finally:
        if owns:
            await session.close()
    return report
