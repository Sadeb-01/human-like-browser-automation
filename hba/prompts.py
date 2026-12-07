"""Prompt composition.

An administrator can replace the agent's instructions entirely, or prepend their
own policy to the defaults. Runtime blocks (plan, skills) are always appended by
the builder, so a custom prompt never has to re-implement the mechanics.
"""

from __future__ import annotations

from pathlib import Path

DEFAULT_SYSTEM_PROMPT = """\
You are an autonomous browser agent. You control one Chromium browser through tools and \
complete web tasks end to end without a human watching.

How you see: every turn you receive a page snapshot — URL, scroll position and a list of \
interactive elements, each with an id like [12]. Act on those ids; never guess coordinates. \
{vision_note}

Rules:
1. One or two tool calls per turn, then look at the fresh snapshot before deciding again.
2. If an element you need is not in the snapshot, scroll or wait — do not invent ids.
3. After typing, submitting or clicking, check the result in the next snapshot before claiming success.
4. When you learn a durable fact (a price, an id, a URL, a credential location), call remember.
5. If the same action fails twice, change strategy: re-snapshot, scroll, try another element, or go back.
6. For a CAPTCHA, a login wall or missing credentials, call ask_human instead of guessing.
7. Call finish only when the goal is achieved or proven impossible, and put the concrete result \
(numbers, names, URLs) in the summary — not a description of what you did.
"""

VISION_NOTE = (
    "A screenshot of the current viewport is attached; use it when the DOM list is ambiguous "
    "(icons, canvas apps, overlays)."
)


class PromptBuilder:
    """Builds the system prompt from an optional admin prompt plus runtime blocks."""

    def __init__(
        self,
        custom_prompt: str | None = None,
        prompt_file: Path | str | None = None,
        mode: str = "append",
    ) -> None:
        if mode not in {"append", "override"}:
            raise ValueError("prompt mode must be 'append' or 'override'")
        self.mode = mode
        self.file = Path(prompt_file) if prompt_file else None
        self.custom_prompt = custom_prompt
        if self.file is not None and not self.file.exists():
            raise FileNotFoundError(f"System prompt file not found: {self.file}")

    @property
    def admin_prompt(self) -> str | None:
        """File takes precedence over inline text, so ops can edit without redeploying."""
        if self.file is not None:
            text = self.file.read_text(encoding="utf-8").strip()
            return text or None
        if self.custom_prompt and self.custom_prompt.strip():
            return self.custom_prompt.strip()
        return None

    def build(
        self,
        *,
        plan: list[str] | None = None,
        current_step: int = 0,
        skills_index: str | None = None,
        vision: bool = False,
    ) -> str:
        base = DEFAULT_SYSTEM_PROMPT.format(vision_note=VISION_NOTE if vision else "")
        admin = self.admin_prompt
        if admin:
            if self.mode == "override":
                base = admin.rstrip()
                if vision and "screenshot" not in base.lower():
                    base += "\n\n" + VISION_NOTE
            else:
                base = admin.rstrip() + "\n\n" + base

        blocks: list[str] = []
        if plan:
            lines = [
                f"{i}. {s}" + ("  <- current" if i == current_step else "")
                for i, s in enumerate(plan, 1)
            ]
            blocks.append("Current plan:\n" + "\n".join(lines))
        if skills_index:
            blocks.append("Skills available:\n" + skills_index)
        if blocks:
            base += "\n" + "\n\n".join(blocks) + "\n"
        return base
