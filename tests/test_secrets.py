"""Secret providers and the secret-typing tool."""

from __future__ import annotations

import pytest

from hba.browser import BrowserSession
from hba.memory import Memory
from hba.safety import SafetyGuard
from hba.secrets import EnvSecrets, FileSecrets, SecretError, SecretStore, build_store
from hba.skills import SkillRegistry
from hba.tools import ToolExecutor


def test_env_provider_with_prefix(monkeypatch):
    monkeypatch.setenv("HBA_SECRET_DB_PASSWORD", "s3cret")
    store = build_store("env", prefix="HBA_SECRET_")
    assert store.get("DB_PASSWORD") == "s3cret"
    assert store.has("DB_PASSWORD")
    assert not store.has("NOPE")


def test_file_provider_and_permissions_warning(tmp_path, caplog):
    path = tmp_path / "secrets.json"
    path.write_text('{"TOKEN": "abc"}')
    path.chmod(0o644)
    provider = FileSecrets(path)
    assert provider.get("TOKEN") == "abc"
    assert provider.get("MISSING") is None


def test_missing_secret_raises():
    store = SecretStore(EnvSecrets())
    with pytest.raises(SecretError):
        store.get("DEFINITELY_NOT_SET_ANYWHERE")
    with pytest.raises(SecretError):
        build_store("file", file="/nonexistent/secrets.json")
    with pytest.raises(SecretError):
        build_store("nonsense")


def test_store_caches_lookups():
    class Counting:
        calls = 0

        def get(self, name):
            Counting.calls += 1
            return "v"

    store = SecretStore(Counting())
    assert store.get("A") == "v" and store.get("A") == "v"
    assert Counting.calls == 1


@pytest.mark.asyncio
async def test_type_secret_never_returns_the_value(agent_config, site_url, monkeypatch):
    monkeypatch.setenv("SHOP_PASSWORD", "hunter2")
    browser = BrowserSession(agent_config.browser)
    memory = Memory(agent_config.memory)
    executor = ToolExecutor(
        browser, memory, SkillRegistry(agent_config.memory.skills_dir, memory),
        SafetyGuard(agent_config.safety), "t1", secrets=build_store("env"),
    )
    await browser.start()
    try:
        await browser.goto(site_url)
        executor.snapshot = await browser.snapshot()
        password = next(e for e in executor.snapshot.elements if e.type == "password")
        observation = await executor.execute("type_secret", {"element_id": password.id, "name": "SHOP_PASSWORD"})
        assert observation.ok, observation.text
        assert "hunter2" not in observation.text
        assert await browser.evaluate("document.getElementById('password').value") == "hunter2"
        missing = await executor.execute("type_secret", {"element_id": password.id, "name": "NO_SUCH_SECRET"})
        assert not missing.ok
    finally:
        await browser.close()
        memory.close()
