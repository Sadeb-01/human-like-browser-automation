"""Scheduling: cron expressions, schedule files, and the daemon loop.

A schedule file is JSON:

    {"schedules": [
       {"name": "daily-report", "cron": "0 7 * * *",
        "goal": "Download yesterday's report from ...", "start_url": "https://..."}
    ]}

The scheduler runs due jobs with the normal Agent; state (last run, last
status) is written back to the file so restarts do not re-run a job twice.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from hba.agent import Agent, RunResult
from hba.config import AgentConfig
from hba.logging_setup import system_logger

_FIELDS = [
    ("minute", 0, 59),
    ("hour", 0, 23),
    ("day of month", 1, 31),
    ("month", 1, 12),
    ("day of week", 0, 7),  # 0 = Sunday; 7 is accepted as Sunday too
]


def _parse_field(expr: str, low: int, high: int) -> set[int]:
    values: set[int] = set()
    for part in expr.split(","):
        part = part.strip()
        if not part:
            raise ValueError("empty cron field")
        step = 1
        if "/" in part:
            part, step_text = part.split("/", 1)
            step = int(step_text)
            if step <= 0:
                raise ValueError("cron step must be positive")
        if part == "*":
            start, end = low, high
        elif "-" in part:
            start_text, end_text = part.split("-", 1)
            start, end = int(start_text), int(end_text)
        else:
            start = end = int(part)
            if step != 1:
                end = high
        if start < low or end > high or start > end:
            raise ValueError(f"cron value {part!r} outside {low}-{high}")
        values.update(range(start, end + 1, step))
    return values


@dataclass(frozen=True)
class CronExpr:
    minute: frozenset[int]
    hour: frozenset[int]
    day: frozenset[int]
    month: frozenset[int]
    weekday: frozenset[int]
    dom_restricted: bool = False
    dow_restricted: bool = False

    @classmethod
    def parse(cls, expr: str) -> CronExpr:
        parts = expr.split()
        if len(parts) != 5:
            raise ValueError(f"Cron expression needs 5 fields, got {len(parts)}: {expr!r}")
        parsed = [_parse_field(part, low, high) for part, (_, low, high) in zip(parts, _FIELDS, strict=True)]
        weekday = {0 if day == 7 else day for day in parsed[4]}
        return cls(
            minute=frozenset(parsed[0]),
            hour=frozenset(parsed[1]),
            day=frozenset(parsed[2]),
            month=frozenset(parsed[3]),
            weekday=frozenset(weekday),
            dom_restricted=parts[2].strip() != "*",
            dow_restricted=parts[4].strip() != "*",
        )

    def matches(self, moment: datetime) -> bool:
        if moment.minute not in self.minute or moment.hour not in self.hour or moment.month not in self.month:
            return False
        dom_ok = moment.day in self.day
        dow_ok = (moment.weekday() + 1) % 7 in self.weekday  # Python: Monday=0
        if self.dom_restricted and self.dow_restricted:
            return dom_ok or dow_ok  # cron's classic OR rule
        return dom_ok and dow_ok

    def next_after(self, moment: datetime, limit_days: int = 366 * 2) -> datetime:
        candidate = moment.replace(second=0, microsecond=0) + timedelta(minutes=1)
        for _ in range(limit_days * 24 * 60):
            if self.matches(candidate):
                return candidate
            candidate += timedelta(minutes=1)
        raise ValueError("No matching time within the search horizon")


@dataclass
class Schedule:
    name: str
    cron: str
    goal: str
    start_url: str | None = None
    enabled: bool = True
    last_run: str | None = None
    last_status: str | None = None
    _expr: CronExpr | None = field(default=None, repr=False)

    @property
    def expr(self) -> CronExpr:
        if self._expr is None:
            self._expr = CronExpr.parse(self.cron)
        return self._expr

    def is_due(self, now: datetime) -> bool:
        if not self.enabled or not self.expr.matches(now):
            return False
        if self.last_run:
            last = datetime.fromisoformat(self.last_run)
            if last >= now.replace(second=0, microsecond=0):
                return False
        return True


class ScheduleStore:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.schedules: list[Schedule] = []
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self.schedules = []
            return
        data = json.loads(self.path.read_text(encoding="utf-8"))
        items = data.get("schedules", data if isinstance(data, list) else [])
        self.schedules = [Schedule(**{k: s.get(k) for k in ("name", "cron", "goal", "start_url", "enabled",
                                                             "last_run", "last_status") if k in s})
                          for s in items]
        for schedule in self.schedules:
            _ = schedule.expr  # validate cron early

    def save(self) -> None:
        payload = {
            "schedules": [
                {
                    "name": s.name,
                    "cron": s.cron,
                    "goal": s.goal,
                    "start_url": s.start_url,
                    "enabled": s.enabled,
                    "last_run": s.last_run,
                    "last_status": s.last_status,
                }
                for s in self.schedules
            ]
        }
        self.path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    def add(self, schedule: Schedule) -> None:
        self.schedules = [s for s in self.schedules if s.name != schedule.name]
        self.schedules.append(schedule)
        self.save()

    def remove(self, name: str) -> bool:
        before = len(self.schedules)
        self.schedules = [s for s in self.schedules if s.name != name]
        if len(self.schedules) != before:
            self.save()
            return True
        return False

    def get(self, name: str) -> Schedule | None:
        return next((s for s in self.schedules if s.name == name), None)

    def due(self, now: datetime | None = None) -> list[Schedule]:
        now = (now or datetime.now()).replace(second=0, microsecond=0)
        return [s for s in self.schedules if s.is_due(now)]


async def run_schedule(schedule: Schedule, config: AgentConfig | None = None) -> RunResult:
    agent = Agent(config)
    try:
        result = await agent.run(schedule.goal, schedule.start_url)
    finally:
        await agent.aclose()
    schedule.last_run = datetime.now().isoformat(timespec="seconds")
    schedule.last_status = "success" if result.success else "failed"
    return result


async def run_forever(
    store: ScheduleStore,
    config: AgentConfig | None = None,
    *,
    poll_seconds: float = 30.0,
    max_cycles: int | None = None,
) -> list[RunResult]:
    """Daemon loop. Jobs due in the same minute run concurrently."""
    results: list[RunResult] = []
    cycles = 0
    while max_cycles is None or cycles < max_cycles:
        cycles += 1
        due = store.due()
        if due:
            system_logger.info("Scheduler firing %d job(s): %s", len(due), ", ".join(s.name for s in due))
            finished = await asyncio.gather(*(run_schedule(s, config) for s in due))
            results.extend(finished)
            store.save()
        await asyncio.sleep(poll_seconds)
    return results
