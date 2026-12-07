"""Guard rails: URL policy, rate limiting and confirmation hooks."""

from __future__ import annotations

import ipaddress
import re
import socket
import time
from collections import deque
from collections.abc import Awaitable, Callable
from urllib.parse import urlparse

from hba.config import SafetyConfig
from hba.errors import SafetyViolation
from hba.logging_setup import system_logger

_BLOCKED_SCHEMES = {"file", "ftp", "chrome", "chrome-extension", "about", "data", "javascript", "view-source"}


class RateLimiter:
    """Sliding-window limiter so the agent cannot hammer a site."""

    def __init__(self, max_per_minute: int = 120) -> None:
        self.max_per_minute = max_per_minute
        self._events: deque[float] = deque()

    def check(self) -> None:
        now = time.monotonic()
        while self._events and now - self._events[0] > 60:
            self._events.popleft()
        if len(self._events) >= self.max_per_minute:
            raise SafetyViolation(
                f"Rate limit reached ({self.max_per_minute} actions/minute); wait before continuing"
            )
        self._events.append(now)


def _is_private(host: str) -> bool:
    """Resolve a hostname and test whether any address is private."""
    if host in {"localhost", "localhost.localdomain"}:
        return True
    try:
        literal = ipaddress.ip_address(host.strip("[]"))
        return literal.is_private or literal.is_loopback or literal.is_link_local
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False  # unresolvable hosts fail at navigation time anyway
    for info in infos:
        try:
            addr = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if addr.is_private or addr.is_loopback or addr.is_link_local:
            return True
    return False


def _domain_matches(host: str, pattern: str) -> bool:
    pattern = pattern.lower().strip()
    host = host.lower().strip(".")
    if pattern.startswith("*."):
        return host.endswith(pattern[1:]) or host == pattern[2:]
    return host == pattern or host.endswith("." + pattern)


class SafetyGuard:
    """Enforces navigation policy and action rate limits."""

    def __init__(
        self,
        config: SafetyConfig | None = None,
        confirm: Callable[[str, dict], Awaitable[bool]] | None = None,
    ) -> None:
        self.config = config or SafetyConfig()
        self.limiter = RateLimiter(self.config.max_actions_per_minute)
        self._confirm = confirm

    def check_url(self, url: str) -> str:
        """Validate a URL before navigation; returns the normalised URL."""
        if not url or not url.strip():
            raise SafetyViolation("Empty URL")
        url = url.strip()
        # "javascript:alert(1)" has no "//" but is still a scheme, so check for
        # an explicit scheme before defaulting to https.
        scheme_match = re.match(r"^([A-Za-z][A-Za-z0-9+.\-]*):", url)
        if scheme_match:
            declared = scheme_match.group(1).lower()
            if declared in _BLOCKED_SCHEMES:
                raise SafetyViolation(f"Scheme {declared!r} is not allowed")
            if declared not in {"http", "https"}:
                raise SafetyViolation(f"Unsupported scheme {declared!r}")
        elif "://" not in url:
            url = "https://" + url
        parsed = urlparse(url)
        scheme = parsed.scheme.lower()
        if scheme in _BLOCKED_SCHEMES:
            raise SafetyViolation(f"Scheme {scheme!r} is not allowed")
        if scheme not in {"http", "https"}:
            raise SafetyViolation(f"Unsupported scheme {scheme!r}")

        host = (parsed.hostname or "").lower()
        if not host:
            raise SafetyViolation(f"URL has no host: {url}")

        if any(_domain_matches(host, d) for d in self.config.blocked_domains):
            raise SafetyViolation(f"Domain {host} is blocked by policy")

        explicitly_allowed = any(_domain_matches(host, d) for d in self.config.allowed_domains)
        if self.config.allowed_domains and not explicitly_allowed:
            raise SafetyViolation(
                f"Domain {host} is not in the allow-list ({', '.join(self.config.allowed_domains)})"
            )
        if self.config.block_private_networks and not explicitly_allowed and _is_private(host):
            raise SafetyViolation(
                f"Refusing to navigate to private address {host}; add it to allowed_domains to permit"
            )
        return url

    def check_action(self) -> None:
        self.limiter.check()

    async def confirm(self, tool: str, args: dict, force: bool = False) -> bool:
        """Ask the operator before a sensitive action; deny if no hook is set.

        ``force`` lets an approval policy request confirmation for a tool that is
        not in the static confirm_tools list.
        """
        if tool not in self.config.confirm_tools and not force:
            return True
        if self._confirm is None:
            system_logger.warning("Denied %s: confirmation required but no handler configured", tool)
            return False
        allowed = await self._confirm(tool, args)
        if not allowed:
            system_logger.warning("Operator denied %s", tool)
        return allowed

    def redact(self, text: str, field_type: str = "") -> str:
        if field_type in self.config.redact_field_types:
            return "***"
        return text
