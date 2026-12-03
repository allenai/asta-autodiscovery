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
    # The line break that ends the file is not part of the text.
    assert engine_args.user_query == 'Focus on "dose-response" effects, χ² welcome'


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16"])
def test_at_file_may_be_what_windows_powershell_writes(tmp_path, encoding):
    """PowerShell 5.1 writes UTF-16 with `>` and Out-File, and a BOM with -Encoding UTF8."""
    path = tmp_path / "intent.md"
    path.write_text("χ² ≥ 3.84\r\n", encoding=encoding)
    assert easy._text_or_file(f"@{path}") == "χ² ≥ 3.84"


def test_at_file_that_is_not_text_is_a_flag_error(tmp_path, capsys):
    path = tmp_path / "intent.md"
    path.write_bytes("café".encode("cp1252"))
    with pytest.raises(SystemExit):
        easy.cli_main(["--intent", f"@{path}", "--out_dir", "o", "d.csv"])
    assert "is not UTF-8 text" in capsys.readouterr().err


def test_text_that_starts_with_at_is_written_with_two():
    assert easy._text_or_file("@@alice collected this") == "@alice collected this"
    assert easy._text_or_file("plain") == "plain"


def test_a_read_only_file_in_the_working_directory_is_still_removed(tmp_path):
    """Windows will not delete a read-only file until the attribute is cleared."""
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    written = work_dir / "written-by-a-cell.txt"
    written.write_text("x")
    written.chmod(0o444)
    easy._remove_work_dir(str(work_dir), str(tmp_path))
    assert not work_dir.exists()


def test_a_missing_at_file_is_a_flag_error(tmp_path, capsys):
    with pytest.raises(SystemExit):
        easy.cli_main(["--intent", f"@{tmp_path / 'missing.md'}", "--out_dir", "o", "d.csv"])
    assert "no such file" in capsys.readouterr().err
