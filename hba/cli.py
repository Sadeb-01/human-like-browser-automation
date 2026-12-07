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
from hba.brain import Brain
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
    if getattr(args, "system_prompt", None):
        config.system_prompt = args.system_prompt
    if getattr(args, "system_prompt_file", None):
        config.system_prompt_file = Path(args.system_prompt_file)
    if getattr(args, "prompt_mode", None):
        config.prompt_mode = args.prompt_mode
    if getattr(args, "vision", None) is not None:
        config.brain.supports_vision = args.vision
    if getattr(args, "schema", None):
        config.result_schema = json.loads(Path(args.schema).read_text(encoding="utf-8"))
    if getattr(args, "approval_policy", None):
        config.approval_policy = args.approval_policy
    if getattr(args, "fallback_models", None):
        config.brain.fallback_models = [m.strip() for m in args.fallback_models.split(",") if m.strip()]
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

    if getattr(args, "result_out", None):
        Path(args.result_out).write_text(json.dumps(result.to_dict(), indent=2) + "\n", encoding="utf-8")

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


async def _models(args: argparse.Namespace) -> int:
    config = _build_config(args)
    brain = Brain(config.brain)
    try:
        models = await brain.list_models()
    except Exception as exc:  # noqa: BLE001
        print(f"Could not reach the endpoint: {exc}")
        return 1
    if not models:
        print("The endpoint does not expose /models. Set HBA_LLM_MODEL manually.")
        return 1
    current = config.brain.model
    width = max(len(m["id"]) for m in models)
    print(f"{'':2}{'model':<{width}}  {'vision':<7} {'context':>8}  owner")
    for model in sorted(models, key=lambda m: m["id"]):
        mark = "*" if model["id"] == current else " "
        vision = {True: "yes", False: "no", None: "?"}[model["supports_vision"]]
        context = model.get("context_window") or "-"
        print(f"{mark} {model['id']:<{width}}  {vision:<7} {str(context):>8}  {model['owned_by']}")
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
    vision = config.brain.supports_vision
    checks.append(("vision", True, {None: "auto-detect", True: "on", False: "off"}[vision]))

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


async def _fanout(args: argparse.Namespace) -> int:
    from hba.fanout import FanoutItem, run_many, summarize

    goals = list(args.goal or [])
    if args.goals_file:
        goals += [line.strip() for line in Path(args.goals_file).read_text().splitlines() if line.strip()]
    if not goals:
        print("Give at least one goal (positional, repeated --goal, or --goals-file)")
        return 2
    items = [FanoutItem(goal, args.url) for goal in goals]
    results = await run_many(items, _build_config(args), concurrency=args.concurrency)
    payload = summarize(results)
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        for item, result in zip(items, results, strict=True):
            print(f"{'OK  ' if result.success else 'FAIL'} {item.label[:50]:<50} {result.summary[:80]}")
        print(f"\n{payload['succeeded']}/{payload['total']} succeeded")
    return 0 if payload["failed"] == 0 else 1


async def _replay(args: argparse.Namespace) -> int:
    from hba.replay import replay

    report = await replay(args.trace, _build_config(args), start_url=args.start_url)
    print(json.dumps(report.to_dict(), indent=2))
    return 0 if report.failed == 0 else 1


def _schedule(args: argparse.Namespace) -> int:
    from hba.scheduler import Schedule, ScheduleStore

    store = ScheduleStore(args.file)
    if args.action == "add":
        store.add(Schedule(name=args.name, cron=args.cron, goal=args.goal, start_url=args.url))
        print(f"Saved schedule {args.name!r}")
    elif args.action == "remove":
        print("Removed" if store.remove(args.name) else f"No schedule {args.name!r}")
    elif args.action == "list":
        if not store.schedules:
            print("No schedules yet.")
        for item in store.schedules:
            status = "enabled" if item.enabled else "paused"
            print(f"{item.name:<20} {item.cron:<15} [{status}] last={item.last_run or '-'} "
                  f"({item.last_status or '-'}) {item.goal[:50]}")
    elif args.action == "run":
        item = store.get(args.name)
        if item is None:
            print(f"No schedule {args.name!r}")
            return 1
        config = _build_config(args)

        async def go() -> int:
            from hba.scheduler import run_schedule

            result = await run_schedule(item, config)
            store.save()
            print(json.dumps(result.to_dict(), indent=2))
            return 0 if result.success else 1

        return asyncio.run(go())
    return 0


async def _scheduler(args: argparse.Namespace) -> int:
    from hba.scheduler import ScheduleStore, run_forever

    store = ScheduleStore(args.file)
    print(f"Watching {len(store.schedules)} schedule(s) in {args.file}; Ctrl-C to stop")
    try:
        await run_forever(store, _build_config(args), poll_seconds=args.interval)
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    return 0


def _serve(args: argparse.Namespace) -> int:
    from hba.api import serve

    serve(_build_config(args), host=args.host, port=args.port)
    return 0


def _sandbox_run(args: argparse.Namespace) -> int:
    from hba.runner import SandboxSpec, build_command, describe_isolation

    spec = SandboxSpec(
        goal=args.goal,
        start_url=args.url,
        image=args.image,
        network=args.network,
        allow_domains=args.allow_domain or [],
        run_dir=Path(args.run_dir) if args.run_dir else None,
    )
    command = build_command(spec)
    if args.dry_run:
        print(describe_isolation())
        print(" ".join(command))
        return 0
    import subprocess

    return subprocess.run(command, check=False).returncode


def _add_prompt_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--system-prompt", help="Inline admin instructions")
    parser.add_argument("--system-prompt-file", help="File with admin instructions (wins over inline)")
    parser.add_argument("--prompt-mode", choices=["append", "override"], help="Keep agent rules or replace them")
    parser.add_argument("--vision", dest="vision", action="store_true", default=None, help="Attach screenshots")
    parser.add_argument("--no-vision", dest="vision", action="store_false", help="Text-only reasoning")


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
    run.add_argument("--schema", help="JSON schema the finish(data=...) result must match")
    run.add_argument("--approval-policy", help="JSON file with approval rules")
    run.add_argument("--fallback-models", help="Comma-separated models to try when the primary fails")
    run.add_argument("--result-out", help="Write the result JSON to this file")
    _add_prompt_flags(run)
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
    resume.add_argument("--schema")
    resume.add_argument("--approval-policy")
    resume.add_argument("--result-out")
    _add_prompt_flags(resume)
    resume.set_defaults(func=_run)

    tasks = sub.add_parser("tasks", help="List recorded tasks")
    tasks.add_argument("--limit", type=int, default=20)
    tasks.set_defaults(func=_tasks)

    skills = sub.add_parser("skills", help="List or show skills")
    skills.add_argument("--show")
    skills.set_defaults(func=_skills)

    models = sub.add_parser("models", help="List models on the configured endpoint")
    models.add_argument("--model", help="Mark this model as current")
    models.set_defaults(func=_models)

    fanout = sub.add_parser("fanout", help="Run independent goals in parallel browsers")
    fanout.add_argument("goal", nargs="*", help="Goals (one per task)")
    fanout.add_argument("--goal", action="append", help="Repeatable goal flag")
    fanout.add_argument("--goals-file", help="One goal per line")
    fanout.add_argument("--url", help="Start URL for every task")
    fanout.add_argument("--concurrency", type=int, default=3)
    fanout.add_argument("--model")
    fanout.add_argument("--allow-private", action="store_true")
    fanout.add_argument("--json", action="store_true")
    fanout.set_defaults(func=_fanout)

    replay = sub.add_parser("replay", help="Re-execute a recorded trace")
    replay.add_argument("trace", help="Path to trace.jsonl")
    replay.add_argument("--start-url")
    replay.add_argument("--allow-private", action="store_true")
    replay.set_defaults(func=_replay)

    schedule = sub.add_parser("schedule", help="Manage cron schedules")
    schedule.add_argument("action", choices=["add", "list", "remove", "run"])
    schedule.add_argument("--file", default="schedules.json")
    schedule.add_argument("--name")
    schedule.add_argument("--cron", help='5-field cron, e.g. "0 7 * * *"')
    schedule.add_argument("--goal")
    schedule.add_argument("--url")
    schedule.add_argument("--model")
    schedule.add_argument("--allow-private", action="store_true")
    schedule.set_defaults(func=_schedule)

    scheduler = sub.add_parser("scheduler", help="Run the schedule daemon")
    scheduler.add_argument("--file", default="schedules.json")
    scheduler.add_argument("--interval", type=float, default=30.0)
    scheduler.add_argument("--model")
    scheduler.add_argument("--allow-private", action="store_true")
    scheduler.set_defaults(func=_scheduler)

    serve_cmd = sub.add_parser("serve", help="Start the HTTP API and live console")
    serve_cmd.add_argument("--host", default="127.0.0.1")
    serve_cmd.add_argument("--port", type=int, default=8000)
    serve_cmd.add_argument("--model")
    serve_cmd.add_argument("--allow-private", action="store_true")
    serve_cmd.set_defaults(func=_serve)

    sandbox = sub.add_parser("sandbox-run", help="Run a task in a hardened Docker container")
    sandbox.add_argument("goal")
    sandbox.add_argument("--url")
    sandbox.add_argument("--image", default="hba-agent:latest")
    sandbox.add_argument("--network", default="bridge")
    sandbox.add_argument("--allow-domain", action="append")
    sandbox.add_argument("--run-dir")
    sandbox.add_argument("--dry-run", action="store_true")
    sandbox.set_defaults(func=_sandbox_run)

    doctor = sub.add_parser("doctor", help="Check the environment")
    doctor.set_defaults(func=_doctor)
    return parser


def main(argv: list[str] | None = None) -> int:
    _load_env()
    args = build_parser().parse_args(argv)
    if args.command in {"run", "resume", "models", "fanout", "replay", "scheduler"}:
        return asyncio.run(args.func(args))
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
