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


def test_new_subcommands_parse():
    fanout = build_parser().parse_args(["fanout", "a", "b", "--concurrency", "2"])
    assert fanout.goal == ["a", "b"] and fanout.concurrency == 2
    replay = build_parser().parse_args(["replay", "trace.jsonl"])
    assert replay.trace == "trace.jsonl"
    schedule = build_parser().parse_args(["schedule", "add", "--name", "n", "--cron", "0 7 * * *",
                                           "--goal", "g"])
    assert schedule.action == "add"
    assert build_parser().parse_args(["serve", "--port", "9000"]).port == 9000
    sandbox = build_parser().parse_args(["sandbox-run", "g", "--dry-run"])
    assert sandbox.dry_run is True


def test_schedule_file_roundtrip(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    path = str(tmp_path / "schedules.json")
    assert main(["schedule", "add", "--file", path, "--name", "nightly",
                 "--cron", "0 3 * * *", "--goal", "fetch report"]) == 0
    capsys.readouterr()
    assert main(["schedule", "list", "--file", path]) == 0
    assert "nightly" in capsys.readouterr().out
    assert main(["schedule", "remove", "--file", path, "--name", "nightly"]) == 0
    assert main(["schedule", "run", "--file", path, "--name", "nightly"]) == 1


def test_schema_and_fallback_flags_load(tmp_path):
    from hba.cli import _build_config

    schema = tmp_path / "s.json"
    schema.write_text('{"type": "object"}')
    args = build_parser().parse_args(["run", "x", "--schema", str(schema),
                                      "--fallback-models", "a, b", "--approval-policy", "p.json"])
    config = _build_config(args)
    assert config.result_schema == {"type": "object"}
    assert config.brain.fallback_models == ["a", "b"]
    assert config.approval_policy == "p.json"
