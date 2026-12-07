"""Tool definitions and their implementations.

The schemas are intentionally terse — every token spent on descriptions is a
token not spent on the page snapshot. Each implementation returns an
:class:`Observation`, never raises: failures are information the model can act
on, and the loop turns repeated failures into a retry or a stop.
"""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hba.browser import BrowserSession, Snapshot
from hba.errors import ActionError, HBAError, SafetyViolation
from hba.logging_setup import system_logger
from hba.memory import Memory
from hba.policy import ApprovalPolicy
from hba.safety import SafetyGuard
from hba.schema import validate
from hba.secrets import SecretStore
from hba.skills import Skill, SkillRegistry

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "navigate",
            "description": "Open a URL in the current tab.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "click",
            "description": "Click an element from the latest snapshot.",
            "parameters": {
                "type": "object",
                "properties": {
                    "element_id": {"type": "integer", "description": "The [n] id from the snapshot"},
                    "button": {"type": "string", "enum": ["left", "right", "middle"]},
                },
                "required": ["element_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "type_text",
            "description": "Click a field and type text into it, replacing existing content.",
            "parameters": {
                "type": "object",
                "properties": {
                    "element_id": {"type": "integer"},
                    "text": {"type": "string"},
                    "submit": {"type": "boolean", "description": "Press Enter afterwards"},
                },
                "required": ["element_id", "text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "press_key",
            "description": "Press a key, e.g. Enter, Tab, Escape, PageDown, Control+A.",
            "parameters": {
                "type": "object",
                "properties": {"key": {"type": "string"}},
                "required": ["key"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "scroll",
            "description": "Scroll the page. Positive amount scrolls down.",
            "parameters": {
                "type": "object",
                "properties": {
                    "amount": {"type": "integer", "description": "Pixels, default 600"},
                    "element_id": {"type": "integer", "description": "Scroll inside this element"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "select_option",
            "description": "Choose an option in a <select> dropdown.",
            "parameters": {
                "type": "object",
                "properties": {"element_id": {"type": "integer"}, "value": {"type": "string"}},
                "required": ["element_id", "value"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "upload_file",
            "description": "Attach a local file to a file input element. Requires confirmation.",
            "parameters": {
                "type": "object",
                "properties": {"element_id": {"type": "integer"}, "path": {"type": "string"}},
                "required": ["element_id", "path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_js",
            "description": "Evaluate JavaScript in the page and return the result. Requires confirmation.",
            "parameters": {
                "type": "object",
                "properties": {"script": {"type": "string"}},
                "required": ["script"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "extract_text",
            "description": "Read text from an element, or the whole page when no id is given.",
            "parameters": {
                "type": "object",
                "properties": {"element_id": {"type": "integer"}},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "screenshot",
            "description": "Capture the current view to a file and return its path.",
            "parameters": {
                "type": "object",
                "properties": {"full_page": {"type": "boolean"}},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "wait",
            "description": "Pause for slow-loading content (max 30 seconds).",
            "parameters": {
                "type": "object",
                "properties": {"seconds": {"type": "number"}},
                "required": ["seconds"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "go_back",
            "description": "Go back to the previous page.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tabs",
            "description": "List open tabs, or switch to one by index.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "switch", "close"]},
                    "index": {"type": "integer"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember",
            "description": "Store a durable fact for later steps and future sessions.",
            "parameters": {
                "type": "object",
                "properties": {"content": {"type": "string"}, "tags": {"type": "string"}},
                "required": ["content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recall",
            "description": "Search stored facts from earlier steps or sessions.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_plan",
            "description": "Record or revise the ordered plan for this task.",
            "parameters": {
                "type": "object",
                "properties": {
                    "steps": {"type": "array", "items": {"type": "string"}},
                    "current": {"type": "integer", "description": "1-based index in progress"},
                },
                "required": ["steps"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "use_skill",
            "description": "Load the full steps of a skill before following it.",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_skill",
            "description": "Save a reusable procedure learned during this task.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "when_to_use": {"type": "string"},
                    "steps": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["name", "description", "steps"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "network_log",
            "description": "List XHR/fetch responses the page made; often cleaner data than the DOM.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url_contains": {"type": "string"},
                    "limit": {"type": "integer", "description": "Most recent N, default 10"},
                    "include_body": {"type": "boolean", "description": "Include response bodies (JSON)"},
                    "clear": {"type": "boolean", "description": "Clear the log afterwards"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "type_secret",
            "description": (
                "Type a named secret into a field without ever seeing its value. "
                "Secrets come from the configured vault (env/file/1password/vault/aws)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "element_id": {"type": "integer"},
                    "name": {"type": "string", "description": "Secret name, e.g. GITHUB_PASSWORD"},
                    "submit": {"type": "boolean"},
                },
                "required": ["element_id", "name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ask_human",
            "description": "Stop and ask the operator for information (credentials, CAPTCHA, a decision).",
            "parameters": {
                "type": "object",
                "properties": {"question": {"type": "string"}},
                "required": ["question"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "finish",
            "description": "End the task with a final answer for the user.",
            "parameters": {
                "type": "object",
                "properties": {
                    "summary": {"type": "string", "description": "The answer, with concrete results"},
                    "success": {"type": "boolean"},
                    "data": {
                        "type": "object",
                        "description": "Structured result; must match the configured result schema",
                    },
                },
                "required": ["summary", "success"],
            },
        },
    },
]


@dataclass
class Observation:
    ok: bool
    text: str
    tool: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    finished: bool = False
    needs_human: bool = False


HumanHook = Callable[[str], Awaitable[str]]


class ToolExecutor:
    """Executes tool calls against a browser session and the memory store."""

    def __init__(
        self,
        browser: BrowserSession,
        memory: Memory,
        skills: SkillRegistry,
        safety: SafetyGuard,
        task_id: str,
        human: HumanHook | None = None,
        secrets: SecretStore | None = None,
        policy: ApprovalPolicy | None = None,
        result_schema: dict[str, Any] | None = None,
    ) -> None:
        self.browser = browser
        self.memory = memory
        self.skills = skills
        self.safety = safety
        self.task_id = task_id
        self.human = human
        self.secrets = secrets
        self.policy = policy
        self.result_schema = result_schema
        self.plan: list[str] = []
        self.current_step: int = 0
        self.snapshot: Snapshot | None = None
        self._handlers: dict[str, Callable[[dict[str, Any]], Awaitable[Observation]]] = {
            "navigate": self._navigate,
            "click": self._click,
            "type_text": self._type_text,
            "press_key": self._press_key,
            "scroll": self._scroll,
            "select_option": self._select_option,
            "upload_file": self._upload_file,
            "run_js": self._run_js,
            "network_log": self._network_log,
            "type_secret": self._type_secret,
            "extract_text": self._extract_text,
            "screenshot": self._screenshot,
            "wait": self._wait,
            "go_back": self._go_back,
            "tabs": self._tabs,
            "remember": self._remember,
            "recall": self._recall,
            "update_plan": self._update_plan,
            "use_skill": self._use_skill,
            "create_skill": self._create_skill,
            "ask_human": self._ask_human,
            "finish": self._finish,
        }

    # ------------------------------------------------------------------ dispatch
    async def execute(self, name: str, args: dict[str, Any]) -> Observation:
        handler = self._handlers.get(name)
        if handler is None:
            return Observation(False, f"Unknown tool {name!r}. Available: {', '.join(self._handlers)}", name)

        started = time.monotonic()
        try:
            self.safety.check_action()
            decision = self._policy_decision(name, args or {})
            if decision is not None and not decision.allowed:
                return Observation(False, f"Blocked by approval policy: {decision.reason}", name)
            policy_approval = decision is not None and decision.needs_approval
            if (policy_approval or name in self.safety.config.confirm_tools) and not await self.safety.confirm(
                name, args, force=policy_approval
            ):
                return Observation(False, f"Action {name} requires operator confirmation and was denied", name)
            observation = await handler(args or {})
        except SafetyViolation as exc:
            observation = Observation(False, f"Blocked by safety policy: {exc}", name)
        except (ActionError, HBAError) as exc:
            observation = Observation(False, str(exc), name)
        except Exception as exc:  # noqa: BLE001 - a tool crash must not kill the run
            system_logger.exception("Tool %s crashed", name)
            observation = Observation(False, f"{type(exc).__name__}: {exc}", name)

        observation.tool = name
        observation.data.setdefault("duration_ms", int((time.monotonic() - started) * 1000))
        system_logger.info("Tool %s -> %s: %s", name, "ok" if observation.ok else "error", observation.text[:200])
        return observation

    def _policy_decision(self, name: str, args: dict[str, Any]):
        if self.policy is None:
            return None
        element_name = None
        if "element_id" in args:
            try:
                element = self._require_element(int(args["element_id"]))
                element_name = f"{element.role} {element.name}"
            except (HBAError, KeyError, TypeError, ValueError):
                element_name = None
        page = getattr(self.browser, "page", None)
        url = getattr(page, "url", None) if page is not None else None
        return self.policy.evaluate(name, element_name, url)

    # ------------------------------------------------------------------ page tools
    async def _navigate(self, args: dict[str, Any]) -> Observation:
        url = self.safety.check_url(str(args.get("url", "")))
        await self.browser.goto(url)
        return Observation(True, f"Navigated to {url}")

    async def _click(self, args: dict[str, Any]) -> Observation:
        element_id = int(args["element_id"])
        element = self._require_element(element_id)
        await self.browser.click(element_id, button=args.get("button", "left"))
        return Observation(True, f"Clicked [{element_id}] {element.role} {element.name!r}")

    async def _type_text(self, args: dict[str, Any]) -> Observation:
        element_id = int(args["element_id"])
        element = self._require_element(element_id)
        text = str(args.get("text", ""))
        await self.browser.fill(element_id, text, submit=bool(args.get("submit", False)))
        shown = self.safety.redact(text, element.type)
        return Observation(True, f"Typed {shown!r} into [{element_id}] {element.name!r}")

    async def _press_key(self, args: dict[str, Any]) -> Observation:
        key = str(args["key"])
        await self.browser.press(key)
        return Observation(True, f"Pressed {key}")

    async def _scroll(self, args: dict[str, Any]) -> Observation:
        amount = int(args.get("amount", 600))
        element_id = args.get("element_id")
        await self.browser.scroll(amount, int(element_id) if element_id is not None else None)
        return Observation(True, f"Scrolled {'down' if amount >= 0 else 'up'} {abs(amount)}px")

    async def _select_option(self, args: dict[str, Any]) -> Observation:
        element_id = int(args["element_id"])
        value = str(args["value"])
        await self.browser.select_option(element_id, value)
        return Observation(True, f"Selected {value!r} in [{element_id}]")

    async def _upload_file(self, args: dict[str, Any]) -> Observation:
        element_id = int(args["element_id"])
        path = Path(str(args.get("path", "")))
        if not path.exists():
            return Observation(False, f"File not found: {path}")
        self._require_element(element_id)
        await self.browser.upload(element_id, str(path))
        return Observation(True, f"Uploaded {path.name} to [{element_id}]")

    async def _run_js(self, args: dict[str, Any]) -> Observation:
        script = str(args.get("script", "")).strip()
        if not script:
            return Observation(False, "Empty script")
        result = await self.browser.evaluate(script)
        text = json.dumps(result, ensure_ascii=False, default=str)
        if len(text) > 4000:
            text = text[:4000] + " …[truncated]"
        return Observation(True, f"JavaScript result: {text}", data={"result": result})

    async def _network_log(self, args: dict[str, Any]) -> Observation:
        entries = self.browser.network_entries(
            limit=int(args.get("limit", 10)), url_contains=str(args.get("url_contains", ""))
        )
        include_body = bool(args.get("include_body", False))
        lines = [e.describe(max_chars=2000) if include_body else e.describe(max_chars=0) for e in entries]
        if bool(args.get("clear", False)):
            self.browser.clear_network()
        if not lines:
            return Observation(True, "No captured network responses", data={"entries": []})
        return Observation(
            True,
            f"{len(lines)} captured response(s):\n" + "\n".join(lines),
            data={"entries": [{"url": e.url, "status": e.status} for e in entries]},
        )

    async def _type_secret(self, args: dict[str, Any]) -> Observation:
        element_id = int(args["element_id"])
        name = str(args.get("name", "")).strip()
        if not name:
            return Observation(False, "Secret name is required")
        if self.secrets is None:
            return Observation(False, "No secret provider configured; use type_text instead")
        element = self._require_element(element_id)
        value = self.secrets.get(name)
        await self.browser.fill(element_id, value, submit=bool(args.get("submit", False)))
        return Observation(True, f"Typed secret {name!r} (***) into [{element_id}] {element.name!r}")

    async def _extract_text(self, args: dict[str, Any]) -> Observation:
        element_id = args.get("element_id")
        text = await self.browser.text_of(int(element_id) if element_id is not None else None)
        cleaned = " ".join(text.split())
        if len(cleaned) > 6000:
            cleaned = cleaned[:6000] + " …[truncated]"
        target = f"[{element_id}]" if element_id is not None else "page"
        return Observation(True, f"Text of {target}: {cleaned}", data={"text": cleaned})

    async def _screenshot(self, args: dict[str, Any]) -> Observation:
        path = await self.browser.screenshot(full_page=bool(args.get("full_page", False)))
        return Observation(True, f"Screenshot saved to {path}", data={"path": str(path)})

    async def _wait(self, args: dict[str, Any]) -> Observation:
        seconds = max(0.0, min(float(args.get("seconds", 1)), 30.0))
        await self.browser.wait(seconds)
        return Observation(True, f"Waited {seconds:.1f}s")

    async def _go_back(self, args: dict[str, Any]) -> Observation:
        await self.browser.back()
        return Observation(True, "Went back")

    async def _tabs(self, args: dict[str, Any]) -> Observation:
        action = args.get("action", "list")
        pages = self.browser.pages()
        if action == "list":
            urls = [p.url for p in pages]
            return Observation(True, "Tabs: " + json.dumps(urls), data={"tabs": urls})
        index = int(args.get("index", 0))
        if action == "switch":
            await self.browser.switch_tab(index)
            return Observation(True, f"Switched to tab {index}")
        if action == "close":
            await self.browser.close_tab(index)
            return Observation(True, f"Closed tab {index}")
        return Observation(False, f"Unknown tabs action {action!r}")

    # ------------------------------------------------------------------ memory tools
    async def _remember(self, args: dict[str, Any]) -> Observation:
        content = str(args.get("content", "")).strip()
        if not content:
            return Observation(False, "Nothing to remember")
        tags = [t.strip() for t in str(args.get("tags", "")).split(",") if t.strip()]
        self.memory.remember(content, task_id=self.task_id, tags=tags)
        return Observation(True, f"Remembered: {content[:200]}")

    async def _recall(self, args: dict[str, Any]) -> Observation:
        query = str(args.get("query", ""))
        facts = self.memory.search_facts(query, limit=5)
        if not facts:
            return Observation(True, f"No stored facts match {query!r}")
        lines = [f"- {f['content']}" for f in facts]
        return Observation(True, "Recalled:\n" + "\n".join(lines), data={"facts": facts})

    # ------------------------------------------------------------------ planning tools
    async def _update_plan(self, args: dict[str, Any]) -> Observation:
        steps = [str(s) for s in args.get("steps", [])]
        if not steps:
            return Observation(False, "Plan needs at least one step")
        self.plan = steps
        self.current_step = int(args.get("current", 0))
        return Observation(True, f"Plan updated ({len(steps)} steps, current={self.current_step})")

    async def _use_skill(self, args: dict[str, Any]) -> Observation:
        name = str(args.get("name", ""))
        skill = self.skills.get(name)
        if skill is None:
            available = ", ".join(s.name for s in self.skills.all())
            return Observation(False, f"No skill {name!r}. Available: {available}")
        if self.memory.get_skill(name):
            self.memory.record_skill_use(name)
        return Observation(True, skill.render())

    async def _create_skill(self, args: dict[str, Any]) -> Observation:
        steps = [str(s) for s in args.get("steps", [])]
        if not steps:
            return Observation(False, "A skill needs at least one step")
        name = str(args.get("name", "")).strip().lower().replace(" ", "-")
        skill = Skill(
            name=name,
            description=str(args.get("description", "")),
            when_to_use=str(args.get("when_to_use", "")),
            steps=steps,
            source="learned",
        )
        self.skills.save(skill)
        return Observation(True, f"Saved skill {name!r} with {len(steps)} steps")

    # ------------------------------------------------------------------ control
    async def _ask_human(self, args: dict[str, Any]) -> Observation:
        question = str(args.get("question", "")).strip()
        if self.human is None:
            return Observation(
                False,
                f"Cannot ask a human in unattended mode. Question was: {question}",
                needs_human=True,
            )
        answer = await self.human(question)
        return Observation(True, f"Human answered: {answer}", needs_human=True)

    async def _finish(self, args: dict[str, Any]) -> Observation:
        summary = str(args.get("summary", "")).strip() or "Task finished"
        success = bool(args.get("success", True))
        payload = args.get("data")
        if self.result_schema is not None:
            if payload is None:
                return Observation(
                    False,
                    "This task has a result schema: call finish again with a 'data' object matching it.",
                )
            problems = validate(payload, self.result_schema)
            if problems:
                return Observation(
                    False, "Result does not match the schema:\n- " + "\n- ".join(problems[:20])
                )
        data: dict[str, Any] = {"success": success, "summary": summary}
        if payload is not None:
            data["result"] = payload
        return Observation(True, summary, finished=True, data=data)

    # ------------------------------------------------------------------ helpers
    def _require_element(self, element_id: int):
        if self.snapshot is None:
            raise ActionError("No snapshot yet; refresh before acting")
        try:
            return self.snapshot.element(element_id)
        except HBAError as exc:
            raise ActionError(f"{exc}. Take a fresh snapshot before acting.") from exc

    @staticmethod
    def artifact_dir(run_dir: Path) -> Path:
        path = run_dir / "artifacts"
        path.mkdir(parents=True, exist_ok=True)
        return path
