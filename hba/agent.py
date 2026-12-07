"""The agent loop: observe, decide, act, recover, remember, finish.

The loop is deliberately explicit rather than a framework abstraction: every
step produces a snapshot, a model decision, tool observations and a trace line,
which is what makes failures diagnosable after the fact.
"""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from hba.brain import Brain, Decision, Policy
from hba.browser import BrowserSession, Snapshot
from hba.config import AgentConfig
from hba.errors import BrainError, HBAError, SafetyViolation, TaskFailed
from hba.logging_setup import configure_logging, reset_run_id, set_run_id, system_logger
from hba.memory import Memory
from hba.policy import ApprovalPolicy, build_policy
from hba.prompts import PromptBuilder
from hba.safety import SafetyGuard
from hba.secrets import SecretStore, build_store
from hba.skills import SkillRegistry
from hba.tools import TOOL_SCHEMAS, HumanHook, Observation, ToolExecutor


@dataclass
class RunResult:
    task_id: str
    success: bool
    summary: str
    steps: int
    duration_s: float
    tokens: int = 0
    run_dir: Path | None = None
    error: str | None = None
    result: dict[str, Any] | None = None
    observations: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "success": self.success,
            "summary": self.summary,
            "steps": self.steps,
            "duration_s": round(self.duration_s, 2),
            "tokens": self.tokens,
            "run_dir": str(self.run_dir) if self.run_dir else None,
            "error": self.error,
            "result": self.result,
        }


class Agent:
    """Runs one task at a time. Create a new Agent (or call run again) per task."""

    def __init__(
        self,
        config: AgentConfig | None = None,
        *,
        brain: Policy | Brain | None = None,
        memory: Memory | None = None,
        skills: SkillRegistry | None = None,
        browser: BrowserSession | None = None,
        human: HumanHook | None = None,
        confirm: Callable[[str, dict], Awaitable[bool]] | None = None,
    ) -> None:
        self.config = config or AgentConfig()
        configure_logging(self.config.log_level)
        self.memory = memory or Memory(self.config.memory)
        self.brain: Policy = brain or Brain(self.config.brain)
        self.skills = skills or SkillRegistry(self.config.memory.skills_dir, self.memory)
        self.browser = browser or BrowserSession(self.config.browser)
        self.safety = SafetyGuard(self.config.safety, confirm=confirm)
        self.policy: ApprovalPolicy = build_policy(self.config.approval_policy)
        self.secrets: SecretStore | None = None
        if self.config.secrets_provider:
            self.secrets = build_store(
                self.config.secrets_provider,
                file=self.config.secrets_file,
                prefix=self.config.secrets_prefix,
            )
        self.human = human
        self._owns_browser = browser is None
        self.prompt_builder = PromptBuilder(
            self.config.system_prompt, self.config.system_prompt_file, self.config.prompt_mode
        )
        self._vision = bool(self.config.brain.supports_vision)
        self._last_snapshot: Snapshot | None = None

    # ------------------------------------------------------------------ public API
    async def run(
        self,
        goal: str,
        start_url: str | None = None,
        task_id: str | None = None,
    ) -> RunResult:
        if not goal.strip():
            raise ValueError("goal must not be empty")

        task = self.memory.get_task(task_id) if task_id else None
        if task is None:
            task_id = self.memory.create_task(goal, start_url)
            resumed_from: list[dict[str, Any]] = []
        else:
            resumed_from = self.memory.get_steps(task_id)
            goal = task["goal"]
            start_url = start_url or task.get("start_url")
            self.memory.update_task(task_id, status="running")

        run_dir = Path(self.config.memory.runs_dir) / task_id
        run_dir.mkdir(parents=True, exist_ok=True)
        trace_path = run_dir / "trace.jsonl"
        token = set_run_id(task_id)
        started = time.monotonic()
        steps_taken = 0
        result: RunResult | None = None

        self._vision = await self._resolve_vision()
        self._last_snapshot = None
        system_logger.info("Task %s started: %s (vision=%s)", task_id, goal, self._vision)
        try:
            await self.browser.start()
            if start_url:
                try:
                    await self.browser.goto(self.safety.check_url(start_url))
                except SafetyViolation as exc:
                    return self._finish(
                        task_id, False, f"Blocked start URL: {exc}", 0, started, run_dir, error=str(exc)
                    )

            executor = ToolExecutor(
                self.browser,
                self.memory,
                self.skills,
                self.safety,
                task_id,
                human=self.human,
                secrets=self.secrets,
                policy=self.policy,
                result_schema=self.config.result_schema,
            )
            history = self._initial_history(goal, start_url, resumed_from, executor)
            consecutive_errors = 0
            last_summary = ""

            for step in range(1, self.config.max_steps + 1):
                if time.monotonic() - started > self.config.max_runtime_s:
                    last_summary = f"Runtime budget of {self.config.max_runtime_s}s exhausted"
                    break

                snapshot = await self.browser.snapshot()
                executor.snapshot = snapshot
                observation_text = self._render_observation(snapshot)

                if self.config.screenshot_every_step or self.config.browser.screenshot_on_step:
                    shot = await self.browser.screenshot(run_dir / f"step_{step:02d}.png")
                    observation_text += f"\nScreenshot: {shot}"

                messages = self._build_messages(history, observation_text, executor)
                if self._vision:
                    await self._attach_screenshot(messages, snapshot)
                decision = await self.brain.decide(messages, TOOL_SCHEMAS)
                steps_taken = step

                if not decision.tool_calls:
                    # Text-only reply: accept it as the answer, but never loop on
                    # an empty message.
                    last_summary = decision.content.strip()
                    if last_summary:
                        self._trace(trace_path, step, snapshot, decision, [])
                        break
                    history.append({"role": "user", "content": "Respond by calling a tool, or call finish."})
                    continue

                history.append(self._assistant_message(decision))
                observations: list[Observation] = []
                for call in decision.tool_calls:
                    observation = await executor.execute(call.name, call.arguments)
                    observations.append(observation)
                    history.append(
                        {"role": "tool", "tool_call_id": call.id, "content": observation.text[:4000]}
                    )
                    self.memory.add_step(
                        task_id, step, call.name, call.arguments, observation.text, observation.ok
                    )
                    if observation.finished:
                        last_summary = observation.data.get("summary", observation.text)
                        success = bool(observation.data.get("success", True))
                        self.memory.update_task(task_id, status="completed" if success else "failed",
                                                summary=last_summary)
                        self._trace(trace_path, step, snapshot, decision, observations)
                        result = self._finish(
                            task_id, success, last_summary, step, started, run_dir,
                            result=observation.data.get("result"),
                        )
                        return result
                    if observation.needs_human:
                        self._trace(trace_path, step, snapshot, decision, observations)
                        self.memory.update_task(task_id, status="paused", summary=observation.text)
                        return self._finish(
                            task_id, False, observation.text, step, started, run_dir,
                            error="waiting for human input",
                        )

                if all(not o.ok for o in observations):
                    consecutive_errors += 1
                else:
                    consecutive_errors = 0
                self._trace(trace_path, step, snapshot, decision, observations)

                if consecutive_errors >= self.config.max_consecutive_errors:
                    last_summary = (
                        f"Stopped after {consecutive_errors} consecutive tool failures. "
                        f"Last error: {observations[-1].text}"
                    )
                    break

            status = "completed" if last_summary and not last_summary.startswith("Stopped") else "failed"
            self.memory.update_task(task_id, status=status, summary=last_summary or "No final answer")
            result = self._finish(
                task_id,
                success=status == "completed",
                summary=last_summary or "The agent stopped without a final answer",
                steps=steps_taken,
                started=started,
                run_dir=run_dir,
                error=None if status == "completed" else last_summary or "step or runtime budget exhausted",
            )
            return result
        except (BrainError, TaskFailed, HBAError) as exc:
            system_logger.error("Task %s failed: %s", task_id, exc)
            self.memory.update_task(task_id, status="failed", summary=str(exc))
            return self._finish(task_id, False, str(exc), steps_taken, started, run_dir, error=str(exc))
        finally:
            if self._owns_browser:
                await self.browser.close()
            reset_run_id(token)

    async def resume(self, task_id: str) -> RunResult:
        task = self.memory.get_task(task_id)
        if task is None:
            raise TaskFailed(f"No task {task_id!r} in memory")
        return await self.run(task["goal"], task.get("start_url"), task_id=task_id)

    # ------------------------------------------------------------------ internals
    def _initial_history(
        self,
        goal: str,
        start_url: str | None,
        resumed_from: list[dict[str, Any]],
        executor: ToolExecutor,
    ) -> list[dict[str, Any]]:
        history: list[dict[str, Any]] = [
            {"role": "user", "content": f"Goal: {goal}" + (f"\nStart URL: {start_url}" if start_url else "")}
        ]
        if resumed_from:
            summary = "\n".join(
                f"step {s['idx']} {s['tool']} -> {'ok' if s['ok'] else 'error'}: {s['observation'][:160]}"
                for s in resumed_from[-15:]
            )
            history.append(
                {"role": "user", "content": f"Resuming an earlier run. Previous steps:\n{summary}\nContinue."}
            )
            system_logger.info("Resumed task with %d prior steps", len(resumed_from))
        return history

    async def _resolve_vision(self) -> bool:
        """Use the configured flag, or ask the endpoint when it is set to auto."""
        configured = self.config.brain.supports_vision
        if configured is not None:
            return configured
        if isinstance(self.brain, Brain):
            try:
                return await self.brain.detect_vision()
            except Exception as exc:  # noqa: BLE001 - capability probing must not break a run
                system_logger.warning("Vision detection failed: %s", exc)
        return False

    async def _attach_screenshot(self, messages: list[dict[str, Any]], snapshot: Snapshot) -> None:
        """Attach the current viewport to the last user turn as a JPEG data URL.

        With set-of-marks enabled the image carries numbered boxes that match the
        snapshot ids, which is the single biggest accuracy win for vision models.
        """
        import base64

        if self.config.browser.set_of_marks:
            image = await self.browser.screenshot_with_marks(
                snapshot, quality=self.config.browser.screenshot_quality
            )
        else:
            image = await self.browser.screenshot_bytes(quality=self.config.browser.screenshot_quality)
        data_url = "data:image/jpeg;base64," + base64.b64encode(image).decode()
        text = messages[-1]["content"]
        messages[-1] = {
            "role": "user",
            "content": [
                {"type": "text", "text": text},
                {"type": "image_url", "image_url": {"url": data_url, "detail": "auto"}},
            ],
        }

    def _system_prompt(self, executor: ToolExecutor) -> str:
        return self.prompt_builder.build(
            plan=executor.plan,
            current_step=executor.current_step,
            skills_index=self.skills.render_index() if self.config.auto_use_skills else None,
            vision=self._vision,
        )

    def _build_messages(
        self, history: list[dict[str, Any]], observation: str, executor: ToolExecutor
    ) -> list[dict[str, Any]]:
        messages = [{"role": "system", "content": self._system_prompt(executor)}]
        messages.extend(self._compact(history))
        messages.append({"role": "user", "content": "Current page state:\n" + observation})
        return messages

    def _compact(self, history: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Keep the history under budget, dropping the oldest tool output first."""
        budget = self.config.history_max_chars
        total = sum(len(str(m.get("content") or "")) for m in history)
        if total <= budget:
            return history

        compacted = list(history)
        # First pass: truncate old tool observations (they are re-derivable).
        for msg in compacted[:-6]:
            if msg.get("role") == "tool" and len(str(msg.get("content", ""))) > 300:
                msg["content"] = str(msg["content"])[:300] + " …[trimmed]"
        total = sum(len(str(m.get("content") or "")) for m in compacted)
        if total <= budget:
            return compacted

        # Second pass: replace the oldest half with a digest.
        cut = max(2, len(compacted) // 2)
        dropped = compacted[:cut]
        digest_lines = []
        for m in dropped:
            role = m.get("role")
            content = " ".join(str(m.get("content") or "").split())[:160]
            digest_lines.append(f"{role}: {content}")
        digest = "Earlier steps (compressed):\n" + "\n".join(digest_lines[-25:])
        return [{"role": "user", "content": digest}] + compacted[cut:]

    @staticmethod
    def _assistant_message(decision: Decision) -> dict[str, Any]:
        return {
            "role": "assistant",
            "content": decision.content or None,
            "tool_calls": [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
                }
                for call in decision.tool_calls
            ],
        }

    def _render_observation(self, snapshot: Snapshot) -> str:
        text = ""
        previous = self._last_snapshot
        if self.config.diff_snapshots and previous is not None:
            text, ratio = snapshot.render_diff(previous)
            if ratio > 0.6:  # the page was rewritten; a diff would be longer than a full render
                text = ""
        if not text:
            text = snapshot.render(max_text=self.config.include_page_text_chars)
        self._last_snapshot = snapshot
        if len(text) > self.config.max_snapshot_chars:
            text = text[: self.config.max_snapshot_chars] + "\n…[snapshot truncated]"
        return text

    def _trace(
        self,
        path: Path,
        step: int,
        snapshot: Snapshot,
        decision: Decision,
        observations: list[Observation],
    ) -> None:
        entry = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "step": step,
            "url": snapshot.url,
            "elements": len(snapshot.elements),
            "assistant": decision.content[:500],
            "tool_calls": [
                {"name": c.name, "args": c.arguments, "element": self._element_ref(snapshot, c.arguments)}
                for c in decision.tool_calls
            ],
            "observations": [
                {"tool": o.tool, "ok": o.ok, "text": o.text[:500]} for o in observations
            ],
            "usage": decision.usage,
        }
        try:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError as exc:  # pragma: no cover
            system_logger.warning("Could not write trace: %s", exc)

    @staticmethod
    def _element_ref(snapshot: Snapshot, args: dict[str, Any]) -> dict[str, str] | None:
        """Record what an element id pointed at, so replay can re-resolve it later."""
        element_id = args.get("element_id")
        if element_id is None:
            return None
        try:
            element = snapshot.element(int(element_id))
        except (HBAError, KeyError, TypeError, ValueError):
            return None
        return {"role": element.role, "name": element.name, "type": element.type}

    def _finish(
        self,
        task_id: str,
        success: bool,
        summary: str,
        steps: int,
        started: float,
        run_dir: Path,
        error: str | None = None,
        result: dict[str, Any] | None = None,
    ) -> RunResult:
        duration = time.monotonic() - started
        tokens = getattr(self.brain, "total_tokens", 0)
        system_logger.info(
            "Task %s %s in %d steps (%.1fs)", task_id, "succeeded" if success else "failed", steps, duration
        )
        return RunResult(
            task_id=task_id,
            success=success,
            summary=summary,
            steps=steps,
            duration_s=duration,
            tokens=tokens,
            run_dir=run_dir,
            error=error,
            result=result,
        )

    async def aclose(self) -> None:
        await self.browser.close()
        self.memory.close()
