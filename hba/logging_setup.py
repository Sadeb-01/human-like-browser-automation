"""Logging configuration with run-scoped context and secret redaction."""

from __future__ import annotations

import contextvars
import logging
import re
import sys
from pathlib import Path

system_logger = logging.getLogger("hba")

_run_id: contextvars.ContextVar[str] = contextvars.ContextVar("hba_run_id", default="-")

# Anything that looks like a bearer token, API key or password value.
_SECRET_PATTERNS = [
    re.compile(r"(sk-[A-Za-z0-9_\-]{8,})"),
    re.compile(r"(gh[pousr]_[A-Za-z0-9]{8,})"),
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE),
    re.compile(r"((?:api[_-]?key|token|password|secret)\s*[=:]\s*)\S+", re.IGNORECASE),
]


class RedactingFormatter(logging.Formatter):
    """Formatter that strips credentials and tags each line with the run id."""

    def format(self, record: logging.LogRecord) -> str:  # noqa: A003 - stdlib name
        text = super().format(record)
        for pattern in _SECRET_PATTERNS:
            text = pattern.sub(lambda m: m.group(1) + "***" if m.groups() else "***", text)
        return text


def set_run_id(run_id: str) -> contextvars.Token:
    """Attach a run id to every log record emitted from this context."""
    return _run_id.set(run_id)


def reset_run_id(token: contextvars.Token) -> None:
    _run_id.reset(token)


def configure_logging(level: str = "INFO", log_file: Path | None = None, quiet: bool = False) -> None:
    """Configure the ``hba`` logger once. Safe to call repeatedly."""
    root = logging.getLogger("hba")
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    root.propagate = False

    if root.handlers:
        return

    fmt = RedactingFormatter("%(asctime)s %(levelname)-7s [%(run_id)s] %(name)s: %(message)s", "%H:%M:%S")

    if not quiet:
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(fmt)
        root.addHandler(stream)

    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(log_file, encoding="utf-8")
        handler.setFormatter(fmt)
        root.addHandler(handler)

    # Inject run id into every record without threading it through call sites.
    old_factory = logging.getLogRecordFactory()

    def factory(*args, **kwargs):  # type: ignore[no-untyped-def]
        record = old_factory(*args, **kwargs)
        record.run_id = _run_id.get()
        return record

    logging.setLogRecordFactory(factory)
