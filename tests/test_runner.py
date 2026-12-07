"""Container command construction for sandboxed runs."""

from __future__ import annotations

from hba.runner import SandboxSpec, build_command, describe_isolation, run_sandboxed


def test_command_is_hardened(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("SECRET_TOKEN", "do-not-leak")
    command = build_command(SandboxSpec(goal="do it", run_dir=tmp_path))
    joined = " ".join(command)
    for flag in ("--read-only", "--cap-drop ALL", "--security-opt no-new-privileges",
                 "--memory 2g", "--pids-limit 256", "--network bridge"):
        assert flag in joined
    assert f"{tmp_path.resolve()}:/out:rw" in joined
    assert "OPENAI_API_KEY=sk-test" in joined
    assert "SECRET_TOKEN" not in joined  # only the allow-listed variables pass through
    assert "do it" in command


def test_allowlist_and_start_url():
    command = build_command(
        SandboxSpec(goal="g", start_url="https://example.com", network="none",
                    allow_domains=["example.com", "*.cdn.example.com"], env={"EXTRA": "1"})
    )
    joined = " ".join(command)
    assert "--network none" in joined
    assert "ALLOWED_DOMAINS=example.com,*.cdn.example.com" in joined
    assert "EXTRA=1" in joined
    assert "--start-url https://example.com" in joined


def test_dry_run_returns_command_without_docker():
    command = run_sandboxed(SandboxSpec(goal="g"), dry_run=True)
    assert isinstance(command, list) and command[0] == "docker"
    assert "no-new-privileges" in describe_isolation()
