"""Human-like mouse and keyboard motion.

Two backends share one interface:

* :class:`CDPHumanizer` (default) drives Chromium through Playwright's mouse
  and keyboard APIs, which are dispatched as trusted input events. Works headed
  and headless, no X server required.
* :class:`OSHumanizer` uses ``pyautogui`` for true OS-level events on a real or
  virtual display. It needs ``HBA_USE_OS_INPUT=1`` and the ``osinput`` extra.

The point of either backend is behavioural, not cosmetic: curved pointer paths,
variable inter-event timing, keystroke dwell time and occasional hesitation make
the input stream look like a person rather than a teleporting script.
"""

from __future__ import annotations

import asyncio
import math
import random
from collections.abc import Sequence
from typing import Protocol

from hba.logging_setup import system_logger

Point = tuple[float, float]


def bezier_path(start: Point, end: Point, points: int = 40, curvature: float = 0.25) -> list[Point]:
    """Return a cubic Bezier path from ``start`` to ``end`` with lateral drift.

    Control points are offset perpendicular to the straight line, which is what
    makes the arc look like a hand movement instead of a ruler line.
    """
    if points < 3:
        points = 3
    x0, y0 = start
    x3, y3 = end
    dx, dy = x3 - x0, y3 - y0
    dist = math.hypot(dx, dy) or 1.0
    # Perpendicular unit vector
    px, py = -dy / dist, dx / dist
    bend1 = random.uniform(0.05, curvature) * dist * random.choice((-1, 1))
    bend2 = random.uniform(0.05, curvature) * dist * random.choice((-1, 1))

    c1 = (x0 + dx * random.uniform(0.15, 0.35) + px * bend1, y0 + dy * random.uniform(0.15, 0.35) + py * bend1)
    c2 = (x0 + dx * random.uniform(0.65, 0.85) + px * bend2, y0 + dy * random.uniform(0.65, 0.85) + py * bend2)

    path: list[Point] = []
    for i in range(points):
        t = i / (points - 1)
        mt = 1 - t
        x = mt**3 * x0 + 3 * mt**2 * t * c1[0] + 3 * mt * t**2 * c2[0] + t**3 * x3
        y = mt**3 * y0 + 3 * mt**2 * t * c1[1] + 3 * mt * t**2 * c2[1] + t**3 * y3
        path.append((x, y))
    return path


def keystroke_delays(text: str, base: float = 0.045, jitter: float = 0.05) -> list[float]:
    """Per-character delays: fast bursts, pauses after punctuation and spaces."""
    delays: list[float] = []
    for ch in text:
        delay = max(0.01, random.gauss(base, jitter))
        if ch in " .,;:!?":
            delay += random.uniform(0.03, 0.14)
        if random.random() < 0.03:  # hesitation
            delay += random.uniform(0.25, 0.7)
        delays.append(delay)
    return delays


class Humanizer(Protocol):
    async def move_to(self, x: float, y: float) -> None: ...
    async def click(self, x: float, y: float, button: str = "left") -> None: ...
    async def type_text(self, text: str) -> None: ...
    async def scroll(self, dy: int) -> None: ...


class CDPHumanizer:
    """Humanized input over Playwright's page object."""

    def __init__(self, page, *, speed: float = 0.5, enabled: bool = True) -> None:
        self.page = page
        self.speed = min(max(speed, 0.0), 1.0)
        self.enabled = enabled
        self._pos: Point = (random.uniform(200, 600), random.uniform(150, 450))

    async def move_to(self, x: float, y: float) -> None:
        if not self.enabled:
            self._pos = (x, y)
            return
        dist = math.hypot(x - self._pos[0], y - self._pos[1])
        steps = max(8, min(60, int(dist / 12)))
        path = bezier_path(self._pos, (x, y), points=steps)
        for px, py in path:
            await self.page.mouse.move(px, py)
            await asyncio.sleep(random.uniform(0.001, 0.006) * (1.2 - self.speed))
        self._pos = (x, y)

    async def click(self, x: float, y: float, button: str = "left") -> None:
        await self.move_to(x, y)
        if self.enabled:
            await asyncio.sleep(random.uniform(0.08, 0.25))  # settle before pressing
        await self.page.mouse.down(button=button)
        if self.enabled:
            await asyncio.sleep(random.uniform(0.05, 0.13))
        await self.page.mouse.up(button=button)
        self._pos = (x, y)

    async def type_text(self, text: str) -> None:
        if not self.enabled:
            await self.page.keyboard.type(text)
            return
        for ch, delay in zip(text, keystroke_delays(text), strict=True):
            await self.page.keyboard.type(ch)
            await asyncio.sleep(delay)

    async def scroll(self, dy: int) -> None:
        direction = 1 if dy > 0 else -1
        remaining = abs(int(dy))
        while remaining > 0:
            chunk = min(remaining, random.randint(80, 220))
            await self.page.mouse.wheel(0, direction * chunk)
            remaining -= chunk
            if self.enabled:
                await asyncio.sleep(random.uniform(0.05, 0.18))


class OSHumanizer(CDPHumanizer):
    """OS-level input via pyautogui; falls back to CDP if unavailable."""

    def __init__(self, page, *, speed: float = 0.5, enabled: bool = True) -> None:
        super().__init__(page, speed=speed, enabled=enabled)
        try:
            import pyautogui  # type: ignore

            pyautogui.FAILSAFE = True
            self._gui = pyautogui
        except Exception as exc:  # pragma: no cover - depends on the host
            system_logger.warning("pyautogui unavailable (%s); using CDP input", exc)
            self._gui = None

    async def move_to(self, x: float, y: float) -> None:
        if self._gui is None:
            return await super().move_to(x, y)
        start = self._gui.position()
        path = bezier_path((start[0], start[1]), (x, y), points=max(10, int(math.hypot(x - start[0], y - start[1]) / 10)))
        for px, py in path:
            self._gui.moveTo(int(px), int(py))
            await asyncio.sleep(random.uniform(0.001, 0.005))
        self._pos = (x, y)

    async def click(self, x: float, y: float, button: str = "left") -> None:
        if self._gui is None:
            return await super().click(x, y, button)
        await self.move_to(x, y)
        await asyncio.sleep(random.uniform(0.1, 0.3))
        self._gui.mouseDown(button=button)
        await asyncio.sleep(random.uniform(0.05, 0.15))
        self._gui.mouseUp(button=button)

    async def type_text(self, text: str) -> None:
        if self._gui is None:
            return await super().type_text(text)
        for ch, delay in zip(text, keystroke_delays(text), strict=True):
            self._gui.write(ch)
            await asyncio.sleep(delay)

    async def scroll(self, dy: int) -> None:
        if self._gui is None:
            return await super().scroll(dy)
        for _ in range(abs(int(dy)) // 100):
            self._gui.scroll(100 if dy > 0 else -100)
            await asyncio.sleep(random.uniform(0.05, 0.2))


def build_humanizer(page, *, use_os_input: bool = False, speed: float = 0.5, enabled: bool = True) -> CDPHumanizer:
    cls = OSHumanizer if use_os_input else CDPHumanizer
    return cls(page, speed=speed, enabled=enabled)


def summarize_path(path: Sequence[Point]) -> str:
    """Debug helper used in tests/logs."""
    return f"{len(path)} points from {path[0]} to {path[-1]}"
