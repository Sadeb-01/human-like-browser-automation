import pytest

from hba.config import AgentConfig, BrainConfig, BrowserConfig
from hba.errors import ConfigError


def test_defaults_are_consistent():
    config = AgentConfig()
    assert config.max_steps > 0
    assert config.browser.headless is True
    assert config.safety.block_private_networks is True


def test_xvfb_requires_headed_mode():
    with pytest.raises(ConfigError, match="use_xvfb"):
        BrowserConfig(use_xvfb=True, headless=True)


def test_proxy_and_pool_are_mutually_exclusive():
    with pytest.raises(ConfigError, match="proxy"):
        BrowserConfig(proxy="http://a:1", proxy_pool=["http://b:2"])


def test_invalid_browser_type_rejected():
    with pytest.raises(ConfigError):
        BrowserConfig(browser_type="netscape")


def test_invalid_dialog_policy_rejected():
    with pytest.raises(ConfigError):
        BrowserConfig(dialog_policy="ask")


def test_env_parsing(monkeypatch):
    monkeypatch.setenv("HBA_MAX_STEPS", "7")
    monkeypatch.setenv("HBA_HEADLESS", "false")
    monkeypatch.setenv("HBA_ALLOWED_DOMAINS", "example.com, test.org")
    monkeypatch.setenv("HBA_LLM_MODEL", "custom-model")
    config = AgentConfig.from_env()
    assert config.max_steps == 7
    assert config.browser.headless is False
    assert config.safety.allowed_domains == ["example.com", "test.org"]
    assert config.brain.model == "custom-model"


def test_env_bad_bool_raises(monkeypatch):
    monkeypatch.setenv("HBA_HEADLESS", "maybe")
    with pytest.raises(ConfigError):
        BrowserConfig.from_env()


def test_env_bad_int_raises(monkeypatch):
    monkeypatch.setenv("HBA_MAX_STEPS", "lots")
    with pytest.raises(ConfigError):
        AgentConfig.from_env()


def test_brain_reads_openai_env(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.delenv("HBA_LLM_API_KEY", raising=False)
    assert BrainConfig.from_env().api_key == "sk-test"
