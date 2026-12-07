"""Exception hierarchy for the agent.

Every error raised deliberately by the package derives from :class:`HBAError`,
so callers can distinguish agent failures from unexpected runtime bugs.
"""

from __future__ import annotations


class HBAError(Exception):
    """Base class for all package errors."""


class ConfigError(HBAError):
    """Invalid or missing configuration."""


class BrowserError(HBAError):
    """The browser could not start or a page operation failed."""


class BrainError(HBAError):
    """The language model call failed or returned an unusable response."""


class ActionError(HBAError):
    """A tool could not be executed (bad element id, missing argument, ...)."""


class SafetyViolation(HBAError):
    """An action was blocked by the safety layer."""


class TaskFailed(HBAError):
    """The agent gave up on the task (budget exhausted, unrecoverable error)."""


class MaxStepsExceeded(TaskFailed):
    """The agent hit its step budget without finishing."""
