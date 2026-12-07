"""Cron parsing, due calculation and schedule persistence."""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from hba.scheduler import CronExpr, Schedule, ScheduleStore


def test_cron_fields_and_steps():
    expr = CronExpr.parse("*/15 9-17 * * 1-5")
    assert expr.minute == frozenset({0, 15, 30, 45})
    assert expr.hour == frozenset(range(9, 18))
    assert expr.weekday == frozenset({1, 2, 3, 4, 5})
    assert expr.matches(datetime(2026, 12, 7, 9, 15))  # Monday
    assert not expr.matches(datetime(2026, 12, 6, 9, 15))  # Sunday


def test_cron_lists_and_seven_is_sunday():
    expr = CronExpr.parse("0 0 * * 0,7")
    assert expr.weekday == frozenset({0})
    assert expr.matches(datetime(2026, 12, 6, 0, 0))


def test_dom_and_dow_use_the_or_rule():
    expr = CronExpr.parse("0 0 1 * 1")
    assert expr.matches(datetime(2026, 12, 1, 0, 0))  # 1st, a Tuesday
    assert expr.matches(datetime(2026, 12, 7, 0, 0))  # Monday
    assert not expr.matches(datetime(2026, 12, 8, 0, 0))


@pytest.mark.parametrize("bad", ["* * *", "60 * * * *", "* 24 * * *", "*/0 * * * *", "* * * * 8"])
def test_bad_cron_is_rejected(bad):
    with pytest.raises(ValueError):
        CronExpr.parse(bad)


def test_next_after():
    expr = CronExpr.parse("30 7 * * *")
    assert expr.next_after(datetime(2026, 12, 7, 7, 30)) == datetime(2026, 12, 8, 7, 30)
    assert expr.next_after(datetime(2026, 12, 7, 6, 0)) == datetime(2026, 12, 7, 7, 30)


def test_due_only_once_per_minute():
    schedule = Schedule(name="s", cron="* * * * *", goal="g")
    now = datetime(2026, 12, 7, 12, 0, 30)
    assert schedule.is_due(now)
    schedule.last_run = now.isoformat(timespec="seconds")
    assert not schedule.is_due(now)


def test_disabled_schedule_never_runs():
    schedule = Schedule(name="s", cron="* * * * *", goal="g", enabled=False)
    assert not schedule.is_due(datetime(2026, 12, 7, 12, 0))


def test_store_roundtrip(tmp_path):
    path = tmp_path / "schedules.json"
    store = ScheduleStore(path)
    store.add(Schedule(name="daily", cron="0 7 * * *", goal="fetch report", start_url="https://x"))
    store.add(Schedule(name="hourly", cron="0 * * * *", goal="check"))
    reloaded = ScheduleStore(path)
    assert [s.name for s in reloaded.schedules] == ["daily", "hourly"]
    assert reloaded.get("daily").start_url == "https://x"
    assert reloaded.remove("daily")
    assert not reloaded.remove("daily")
    assert json.loads(path.read_text())["schedules"][0]["name"] == "hourly"


def test_store_rejects_bad_cron_on_load(tmp_path):
    path = tmp_path / "schedules.json"
    path.write_text(json.dumps({"schedules": [{"name": "x", "cron": "nope", "goal": "g"}]}))
    with pytest.raises(ValueError):
        ScheduleStore(path)
