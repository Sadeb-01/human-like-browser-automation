import pytest

from hba.config import SafetyConfig
from hba.errors import SafetyViolation
from hba.safety import RateLimiter, SafetyGuard


def guard(**kwargs) -> SafetyGuard:
    return SafetyGuard(SafetyConfig(**kwargs))


def test_blocks_dangerous_schemes():
    for url in ("file:///etc/passwd", "javascript:alert(1)", "chrome://settings"):
        with pytest.raises(SafetyViolation):
            guard().check_url(url)


def test_blocks_private_networks_by_default():
    with pytest.raises(SafetyViolation, match="private"):
        guard().check_url("http://127.0.0.1:8000/")
    with pytest.raises(SafetyViolation):
        guard().check_url("http://192.168.1.1/")


def test_private_allowed_when_disabled():
    url = guard(block_private_networks=False).check_url("http://127.0.0.1:8000/x")
    assert url.startswith("http://127.0.0.1")


def test_allowlist_restricts_domains():
    g = guard(allowed_domains=["example.com"])
    assert g.check_url("https://example.com/a")
    assert g.check_url("https://www.example.com/a")
    with pytest.raises(SafetyViolation, match="allow-list"):
        g.check_url("https://evil.com")


def test_blocked_domains_win():
    g = guard(blocked_domains=["ads.example.com"])
    with pytest.raises(SafetyViolation, match="blocked"):
        g.check_url("https://ads.example.com/x")


def test_missing_scheme_gets_https():
    assert guard().check_url("example.com") == "https://example.com"


def test_rate_limiter_trips():
    limiter = RateLimiter(max_per_minute=3)
    for _ in range(3):
        limiter.check()
    with pytest.raises(SafetyViolation):
        limiter.check()


@pytest.mark.asyncio
async def test_confirm_denies_without_handler():
    assert await guard().confirm("run_js", {}) is False
    assert await guard().confirm("click", {}) is True


@pytest.mark.asyncio
async def test_confirm_uses_handler():
    async def yes(tool, args):
        return True

    # Without a handler, a sensitive tool is denied by default.
    assert await guard(confirm_tools=["run_js"]).confirm("run_js", {}) is False
    # With a handler that approves, it is allowed.
    assert await SafetyGuard(SafetyConfig(), confirm=yes).confirm("run_js", {}) is True
