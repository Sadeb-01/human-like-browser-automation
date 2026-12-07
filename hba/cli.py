"""Command line interface.

    hba run "find the price of the Pro plan" --url https://example.com
    hba resume 4f2a9c1b7d3e
    hba tasks
    hba skills
    hba doctor
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
from pathlib import Path

from hba import __version__
from hba.agent import Agent
from hba.config import AgentConfig
from hba.memory import Memory
from hba.skills import SkillRegistry


def _load_env() -> None:
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass


def _build_config(args: argparse.Namespace) -> AgentConfig:
    config = AgentConfig.from_env()
    if getattr(args, "headed", False):
        config.browser.headless = False
    if getattr(args, "slow_mo", 0):
        config.browser.humanize = True
    if getattr(args, "model", None):
        config.brain.model = args.model
    if getattr(args, "max_steps", None):
        config.max_steps = args.max_steps
    if getattr(args, "db", None):
        config.memory.db_path = Path(args.db)
    if getattr(args, "skills_dir", None):
        config.memory.skills_dir = Path(args.skills_dir)
    if getattr(args, "allow_private", False):
        config.safety.block_private_networks = False
    if getattr(args, "screenshot", False):
        config.screenshot_every_step = True
    return config


async def _run(args: argparse.Namespace) -> int:
    config = _build_config(args)
    interactive = sys.stdin.isatty() and not args.yes

    async def human(question: str) -> str:
        if not interactive:
            return "No human is available; continue with the information you have or stop."
        return await asyncio.to_thread(input, f"\n[agent asks] {question}\n> ")

    async def confirm(tool: str, call_args: dict) -> bool:
        if args.yes or not interactive:
            return bool(args.yes)
        answer = await asyncio.to_thread(
            input, f"\n[confirm] allow {tool} with {json.dumps(call_args)[:200]}? [y/N] "
        )
        return answer.strip().lower().startswith("y")

    agent = Agent(config, human=human, confirm=confirm)
    try:
        if args.command == "resume":
            result = await agent.resume(args.task_id)
        else:
            result = await agent.run(args.goal, start_url=args.url)
    finally:
        await agent.aclose()

    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
    else:
        print()
        print("SUCCESS" if result.success else "FAILED")
        print(result.summary)
        print(f"\n{result.steps} steps · {result.duration_s:.1f}s · {result.tokens} tokens")
        if result.run_dir:
            print(f"Trace: {result.run_dir / 'trace.jsonl'}")
    return 0 if result.success else 1


def _tasks(args: argparse.Namespace) -> int:
    memory = Memory(_build_config(args).memory)
    rows = memory.list_tasks(limit=args.limit)
    if not rows:
        print("No tasks recorded yet.")
        return 0
    for row in rows:
        summary = (row.get("summary") or "").replace("\n", " ")[:70]
        print(f"{row['id']}  {row['status']:<10} {row['goal'][:60]:<60} {summary}")
    memory.close()
    return 0


def _skills(args: argparse.Namespace) -> int:
    config = _build_config(args)
    memory = Memory(config.memory)
    registry = SkillRegistry(config.memory.skills_dir, memory)
    if args.show:
        skill = registry.get(args.show)
        if skill is None:
            print(f"No skill named {args.show!r}")
            return 1
        print(skill.render())
    else:
        for skill in registry.all():
            print(f"{skill.name:<18} [{skill.source:<7}] {skill.description}")
    memory.close()
    return 0


def _doctor(args: argparse.Namespace) -> int:
    config = _build_config(args)
    checks: list[tuple[str, bool, str]] = []

    checks.append(("python", sys.version_info >= (3, 10), sys.version.split()[0]))

    try:
        import playwright  # noqa: F401

        checks.append(("playwright package", True, "installed"))
    except ImportError:
        checks.append(("playwright package", False, "pip install playwright"))

    cache = Path.home() / ".cache" / "ms-playwright"
    browsers = list(cache.glob("chromium*")) if cache.exists() else []
    checks.append(("chromium browser", bool(browsers), str(browsers[0]) if browsers else "playwright install chromium"))

    key = config.brain.api_key
    checks.append(("llm api key", bool(key), "set" if key else "set HBA_LLM_API_KEY"))
    checks.append(("llm model", bool(config.brain.model), config.brain.model))

    checks.append(("xvfb", shutil.which("Xvfb") is not None, "needed only for headed runs"))

    try:
        memory = Memory(config.memory)
        stats = memory.stats()
        memory.close()
        checks.append(("memory db", True, str(config.memory.db_path) + f" {stats}"))
    except Exception as exc:  # noqa: BLE001
        checks.append(("memory db", False, str(exc)))

    width = max(len(name) for name, _, _ in checks)
    ok = True
    for name, passed, detail in checks:
        ok &= passed or name in {"xvfb"}
        mark = "ok  " if passed else "FAIL"
        print(f"[{mark}] {name:<{width}}  {detail}")
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hba", description="Human-like autonomous browser agent")
    parser.add_argument("--version", action="version", version=f"hba {__version__}")
    parser.add_argument("--db", help="Path to the memory database")
    parser.add_argument("--skills-dir", help="Directory of skill markdown files")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="Run a task")
    run.add_argument("goal")
    run.add_argument("--url", help="Starting URL")
    run.add_argument("--max-steps", type=int)
    run.add_argument("--model")
    run.add_argument("--headed", action="store_true", help="Show the browser window")
    run.add_argument("--slow-mo", action="store_true", help="Keep human-like motion (default)")
    run.add_argument("--screenshot", action="store_true", help="Save a screenshot each step")
    run.add_argument("--allow-private", action="store_true", help="Permit localhost/private IPs")
    run.add_argument("--yes", action="store_true", help="Auto-approve confirmation prompts")
    run.add_argument("--json", action="store_true", help="Machine-readable result")
    run.set_defaults(func=_run)

    resume = sub.add_parser("resume", help="Resume an interrupted task")
    resume.add_argument("task_id")
    resume.add_argument("--max-steps", type=int)
    resume.add_argument("--model")
    resume.add_argument("--headed", action="store_true")
    resume.add_argument("--screenshot", action="store_true")
    resume.add_argument("--allow-private", action="store_true")
    resume.add_argument("--yes", action="store_true")
    resume.add_argument("--json", action="store_true")
    resume.set_defaults(func=_run)

    tasks = sub.add_parser("tasks", help="List recorded tasks")
    tasks.add_argument("--limit", type=int, default=20)
    tasks.set_defaults(func=_tasks)

    skills = sub.add_parser("skills", help="List or show skills")
    skills.add_argument("--show")
    skills.set_defaults(func=_skills)

    doctor = sub.add_parser("doctor", help="Check the environment")
    doctor.set_defaults(func=_doctor)
    return parser


def main(argv: list[str] | None = None) -> int:
    _load_env()
    args = build_parser().parse_args(argv)
    if args.command in {"run", "resume"}:
        return asyncio.run(args.func(args))
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
