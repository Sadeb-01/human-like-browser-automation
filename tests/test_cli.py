import pytest

from hba.cli import build_parser, main


def test_parser_requires_subcommand():
    with pytest.raises(SystemExit):
        build_parser().parse_args([])


def test_run_requires_goal():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["run"])


def test_run_parses_options():
    args = build_parser().parse_args(
        ["run", "find prices", "--url", "https://example.com", "--max-steps", "5", "--headed"]
    )
    assert args.goal == "find prices"
    assert args.max_steps == 5
    assert args.headed is True


def test_tasks_on_empty_db(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["tasks"]) == 0
    assert "No tasks recorded" in capsys.readouterr().out


def test_skills_lists_builtins(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["skills"]) == 0
    out = capsys.readouterr().out
    for name in ("login", "fill-form", "extract-table", "download-file"):
        assert name in out


def test_skills_show_unknown(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["skills", "--show", "nope"]) == 1


def test_doctor_reports_lines(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    code = main(["doctor"])
    out = capsys.readouterr().out
    assert "playwright package" in out
    assert "memory db" in out
    assert code in (0, 1)


def test_prompt_flags_parse():
    args = build_parser().parse_args(
        ["run", "x", "--system-prompt-file", "p.md", "--prompt-mode", "override", "--no-vision"]
    )
    assert args.system_prompt_file == "p.md"
    assert args.prompt_mode == "override"
    assert args.vision is False


def test_models_subcommand_exists():
    args = build_parser().parse_args(["models"])
    assert args.command == "models"
