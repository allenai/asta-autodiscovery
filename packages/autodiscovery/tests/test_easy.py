"""Tests for the simplified ``auto-discovery`` CLI."""

from __future__ import annotations

import os

import pytest
from autodiscovery import easy, run
from autodiscovery.args import ArgParser


def test_engine_namespace_sets_every_engine_argument(tmp_path, monkeypatch):
    """The CLI builds run.main()'s Namespace by hand, so it must keep up with ArgParser."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    captured = []
    monkeypatch.setattr(run, "run_and_report", captured.append)
    dataset = tmp_path / "d.csv"
    dataset.write_text("a,b\n1,2\n")

    easy.cli_main(
        [
            "--model",
            "openai/gpt-4o",
            "--n_experiments",
            "1",
            "--out_dir",
            str(tmp_path / "out"),
            str(dataset),
        ]
    )

    (engine_args,) = captured
    expected = {action.dest for action in ArgParser()._actions if action.dest != "help"}
    missing = expected - set(vars(engine_args))
    if missing:
        pytest.fail(f"auto-discovery does not set engine arguments: {sorted(missing)}")


def test_the_working_directory_is_removed_after_the_run(tmp_path, monkeypatch):
    """It holds links to the data, or on Windows possibly copies, so it must not outlive the run."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    captured = []
    monkeypatch.setattr(run, "run_and_report", captured.append)
    dataset = tmp_path / "d.csv"
    dataset.write_text("a,b\n1,2\n")

    easy.cli_main(
        [
            "--model",
            "openai/gpt-4o",
            "--n_experiments",
            "1",
            "--out_dir",
            str(tmp_path / "out"),
            str(dataset),
        ]
    )

    (engine_args,) = captured
    assert not os.path.exists(engine_args.work_dir)
    assert dataset.exists()


def test_text_flags_read_a_file_given_as_at_path(tmp_path, monkeypatch):
    """Windows PowerShell 5.1 drops double quotes inside native arguments; @file avoids it."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    captured = []
    monkeypatch.setattr(run, "run_and_report", captured.append)
    dataset = tmp_path / "d.csv"
    dataset.write_text("a,b\n1,2\n")
    intent = tmp_path / "intent.md"
    intent.write_text('Focus on "dose-response" effects, χ² welcome\n', encoding="utf-8")

    easy.cli_main(
        ["--model", "openai/gpt-4o", "--n_experiments", "1", "--out_dir", str(tmp_path / "out")]
        + ["--intent", f"@{intent}", str(dataset)]
    )

    (engine_args,) = captured
    assert engine_args.user_query == 'Focus on "dose-response" effects, χ² welcome\n'


def test_a_missing_at_file_is_a_flag_error(tmp_path, capsys):
    with pytest.raises(SystemExit):
        easy.cli_main(["--intent", f"@{tmp_path / 'missing.md'}", "--out_dir", "o", "d.csv"])
    assert "no such file" in capsys.readouterr().err
