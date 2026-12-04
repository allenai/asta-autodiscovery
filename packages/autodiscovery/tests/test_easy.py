"""Tests for the simplified ``auto-discovery`` CLI."""

from __future__ import annotations

import json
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
        ["--model", "openai/gpt-4o", "--n_experiments", "1", "--out_dir", str(tmp_path / "out")]
        + [str(dataset)]
    )

    (engine_args,) = captured
    assert not os.path.exists(engine_args.work_dir)
    assert dataset.exists()
    # What a report rebuilt later needs is in out_dir, not only in the deleted directory.
    metadata = json.loads((tmp_path / "out" / "metadata.json").read_text(encoding="utf-8"))
    assert [d["name"] for d in metadata["datasets"]] == ["d.csv"]


def test_a_failed_startup_check_ends_the_run_with_its_message(tmp_path, monkeypatch):
    """An environment that cannot run code is a usage error, not a traceback."""
    from autodiscovery.agents import CodeExecutionUnavailableError

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    work_dirs = []

    def fail(engine_args):
        work_dirs.append(engine_args.work_dir)
        raise CodeExecutionUnavailableError("AutoDiscovery cannot run code here: no pip")

    monkeypatch.setattr(run, "run_and_report", fail)
    dataset = tmp_path / "d.csv"
    dataset.write_text("a,b\n1,2\n")

    with pytest.raises(SystemExit) as exit_info:
        easy.cli_main(
            ["--model", "openai/gpt-4o", "--n_experiments", "1", "--out_dir", str(tmp_path / "out")]
            + [str(dataset)]
        )

    assert (
        str(exit_info.value) == "auto-discovery: error: AutoDiscovery cannot run code here: no pip"
    )
    assert not os.path.exists(work_dirs[0])
