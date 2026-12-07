"""Skills: reusable, named procedures the agent can discover and follow.

A skill is deliberately boring data — a name, a description of when to use it,
and an ordered list of steps in natural language. That keeps it model-agnostic,
human-editable and reviewable, while still letting the agent compose behaviour
it learned in an earlier session.

Skills come from three places, in increasing priority:

1. built-ins defined below (always available, even without a skills/ directory),
2. markdown files in ``skills/`` (checked into the repo, human-authored),
3. skills the agent saved itself (persisted in memory, optionally written back
   to ``skills/learned/`` for review).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hba.logging_setup import system_logger


@dataclass
class Skill:
    name: str
    description: str
    when_to_use: str = ""
    steps: list[str] = field(default_factory=list)
    source: str = "builtin"
    path: Path | None = None

    def to_markdown(self) -> str:
        lines = [
            "---",
            f"name: {self.name}",
            f"description: {self.description}",
            f"when_to_use: {self.when_to_use}",
            "---",
            "",
            f"# {self.name.replace('-', ' ').title()}",
            "",
            self.description,
            "",
            "## Steps",
            "",
        ]
        lines += [f"{i}. {step}" for i, step in enumerate(self.steps, 1)]
        return "\n".join(lines) + "\n"

    def render(self) -> str:
        steps = "\n".join(f"  {i}. {s}" for i, s in enumerate(self.steps, 1))
        return f"SKILL {self.name}: {self.description}\nWhen to use: {self.when_to_use}\nSteps:\n{steps}"


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Minimal YAML frontmatter parser (strings, lists, folded values)."""
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    block = text[3:end].strip("\n")
    body = text[end + 4 :].lstrip("\n")

    meta: dict[str, Any] = {}
    current_key: str | None = None
    for raw in block.splitlines():
        line = raw.rstrip()
        if not line.strip() or line.strip().startswith("#"):
            continue
        if line.lstrip().startswith("- ") and current_key:
            meta.setdefault(current_key, [])
            if isinstance(meta[current_key], list):
                meta[current_key].append(line.lstrip()[2:].strip())
            continue
        match = re.match(r"^([A-Za-z0-9_\-]+):\s*(.*)$", line)
        if match:
            key, value = match.group(1), match.group(2).strip()
            if value in ("|", ">", ""):
                meta[key] = []
            elif value.startswith("[") and value.endswith("]"):
                meta[key] = [v.strip().strip("'\"") for v in value[1:-1].split(",") if v.strip()]
            else:
                meta[key] = value.strip("'\"")
            current_key = key
    return meta, body


def parse_skill_file(path: Path) -> Skill | None:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        system_logger.warning("Cannot read skill file %s: %s", path, exc)
        return None
    meta, body = _parse_frontmatter(text)
    name = meta.get("name") or path.stem
    description = meta.get("description") or ""

    steps = meta.get("steps") if isinstance(meta.get("steps"), list) else []
    if not steps:
        # Fall back to numbered or bulleted lines under a "## Steps" heading.
        in_steps = False
        for line in body.splitlines():
            stripped = line.strip()
            if stripped.lower().startswith("## step"):
                in_steps = True
                continue
            if in_steps and stripped.startswith("#"):
                break
            if in_steps and re.match(r"^(\d+[.)]|[-*])\s+", stripped):
                steps.append(re.sub(r"^(\d+[.)]|[-*])\s+", "", stripped))
    if not description:
        description = " ".join(body.strip().splitlines()[:1])[:200]
    return Skill(
        name=name,
        description=description,
        when_to_use=str(meta.get("when_to_use") or ""),
        steps=[str(s) for s in steps],
        source="file",
        path=path,
    )


BUILTIN_SKILLS: list[Skill] = [
    Skill(
        name="login",
        description="Sign in to a site with stored credentials.",
        when_to_use="The task needs an authenticated session and a login form is visible.",
        steps=[
            "Locate the email/username field and the password field in the snapshot.",
            "Type the credentials from the task instructions; never invent them.",
            "Click the submit/sign-in button and wait for navigation or an error message.",
            "If a one-time code or CAPTCHA appears, stop and call ask_human.",
            "Verify success by checking for a logout link, account menu or the expected page.",
        ],
    ),
    Skill(
        name="fill-form",
        description="Complete a multi-field form accurately.",
        when_to_use="The page shows a form with labelled inputs, selects or checkboxes.",
        steps=[
            "Map every visible field to a value from the task before typing anything.",
            "Fill text fields one at a time and re-snapshot when the form re-renders.",
            "Use select_option for dropdowns rather than typing into them.",
            "Leave fields that are not required and have no known value empty.",
            "Submit only after checking the values shown in the snapshot, then confirm the success message.",
        ],
    ),
    Skill(
        name="extract-table",
        description="Extract structured rows from a table or repeated card list.",
        when_to_use="The task asks for data from a table, search results or a product list.",
        steps=[
            "Scroll to the table and snapshot to confirm its column headers.",
            "If rows are paginated, note the page control and process one page at a time.",
            "Extract each row as a list of values; use extract_text with an element id for precision.",
            "Save the result with remember so later steps and sessions can reuse it.",
            "Continue to the next page only while rows are new; stop on repeats or an empty page.",
        ],
    ),
    Skill(
        name="download-file",
        description="Locate and download a file from a page.",
        when_to_use="The task requires saving a PDF, CSV, image or archive.",
        steps=[
            "Find the download link or button in the snapshot.",
            "Click it and wait for the download to register.",
            "Confirm the saved path from the observation and report it in the final answer.",
        ],
    ),
]


class SkillRegistry:
    """Loads, searches and persists skills."""

    def __init__(self, skills_dir: Path | str | None = None, memory=None) -> None:
        self.skills_dir = Path(skills_dir) if skills_dir else Path("./skills")
        self.memory = memory
        self._skills: dict[str, Skill] = {}
        self.reload()

    def reload(self) -> None:
        self._skills = {s.name: s for s in BUILTIN_SKILLS}
        if self.skills_dir.exists():
            for path in sorted(self.skills_dir.rglob("*.md")):
                skill = parse_skill_file(path)
                if skill:
                    self._skills[skill.name] = skill
        if self.memory is not None:
            for row in self.memory.list_skills():
                self._skills[row["name"]] = Skill(
                    name=row["name"],
                    description=row["description"],
                    when_to_use=row.get("when_to_use") or "",
                    steps=row.get("steps") or [],
                    source=row.get("source", "learned"),
                )
        system_logger.debug("Loaded %d skills", len(self._skills))

    # ------------------------------------------------------------------ access
    def all(self) -> list[Skill]:
        return sorted(self._skills.values(), key=lambda s: s.name)

    def get(self, name: str) -> Skill | None:
        return self._skills.get(name)

    def search(self, query: str, limit: int = 3) -> list[Skill]:
        if not query.strip():
            return []
        words = {w.lower() for w in re.findall(r"[A-Za-z0-9\-]{3,}", query)}
        scored: list[tuple[int, Skill]] = []
        for skill in self._skills.values():
            haystack = " ".join([skill.name, skill.description, skill.when_to_use]).lower()
            score = sum(1 for w in words if w in haystack)
            if score:
                scored.append((score, skill))
        scored.sort(key=lambda pair: (-pair[0], pair[1].name))
        return [s for _, s in scored[:limit]]

    # ------------------------------------------------------------------ rendering
    def render_index(self) -> str:
        if not self._skills:
            return "No skills are available."
        return "\n".join(f"- {s.name}: {s.description}" for s in self.all())

    def render(self, names: list[str] | None = None) -> str:
        chosen = [self._skills[n] for n in names if n in self._skills] if names else self.all()
        return "\n\n".join(s.render() for s in chosen)

    # ------------------------------------------------------------------ mutation
    def save(self, skill: Skill, persist_file: bool = True) -> Skill:
        skill.source = skill.source or "learned"
        self._skills[skill.name] = skill
        if self.memory is not None:
            self.memory.save_skill(
                skill.name, skill.description, skill.when_to_use, skill.steps, source=skill.source
            )
        if persist_file:
            target_dir = self.skills_dir / "learned"
            target_dir.mkdir(parents=True, exist_ok=True)
            path = target_dir / f"{skill.name}.md"
            path.write_text(skill.to_markdown(), encoding="utf-8")
            skill.path = path
        system_logger.info("Saved skill %s (%d steps)", skill.name, len(skill.steps))
        return skill
