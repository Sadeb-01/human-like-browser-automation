import pytest

from hba.prompts import DEFAULT_SYSTEM_PROMPT, PromptBuilder


def test_default_prompt_contains_core_rules():
    prompt = PromptBuilder().build()
    assert "autonomous browser agent" in prompt
    assert "never guess coordinates" in prompt
    assert "finish" in prompt


def test_append_keeps_agent_rules():
    prompt = PromptBuilder("Always answer in French.", mode="append").build()
    assert prompt.startswith("Always answer in French.")
    assert "never guess coordinates" in prompt


def test_override_replaces_agent_rules():
    prompt = PromptBuilder("You are a strict compliance bot.", mode="override").build()
    assert prompt.startswith("You are a strict compliance bot.")
    assert "never guess coordinates" not in prompt


def test_override_still_adds_runtime_blocks():
    prompt = PromptBuilder("Admin policy.", mode="override").build(
        plan=["open page", "extract price"], current_step=2, skills_index="- login: sign in"
    )
    assert "Admin policy." in prompt
    assert "2. extract price  <- current" in prompt
    assert "- login: sign in" in prompt


def test_file_wins_over_inline_text(tmp_path):
    path = tmp_path / "policy.md"
    path.write_text("From the file.")
    prompt = PromptBuilder("From the argument.", prompt_file=path, mode="override").build()
    assert prompt.startswith("From the file.")
    assert "From the argument." not in prompt


def test_missing_prompt_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        PromptBuilder(prompt_file=tmp_path / "nope.md")


def test_invalid_mode_raises():
    with pytest.raises(ValueError):
        PromptBuilder("x", mode="replace")


def test_vision_note_only_when_vision_enabled():
    assert "screenshot" not in PromptBuilder().build(vision=False).lower()
    assert "screenshot of the current viewport" in PromptBuilder().build(vision=True)


def test_default_prompt_is_not_mutated():
    before = DEFAULT_SYSTEM_PROMPT
    PromptBuilder("custom", mode="override").build(vision=True)
    assert DEFAULT_SYSTEM_PROMPT == before
