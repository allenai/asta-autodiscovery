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


def test_agent_and_library_flags_reach_the_engine(tmp_path, monkeypatch):
    """--prompt_dir, --experiment_max_usd, --max_revisions and --datalib_dir pass through, paths made
    absolute."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.chdir(tmp_path)
    captured = []
    monkeypatch.setattr(run, "run_and_report", captured.append)
    (tmp_path / "d.csv").write_text("a,b\n1,2\n")
    (tmp_path / "prompts").mkdir()
    (tmp_path / "lib").mkdir()

    easy.cli_main(
        [
            "--model",
            "openai/gpt-4o",
            "--n_experiments",
            "1",
            "--out_dir",
            "out",
            "--prompt_dir",
            "prompts",
            "--experiment_max_usd",
            "0.5",
            "--max_revisions",
            "5",
            "--datalib_dir",
            "lib",
            "d.csv",
        ]
    )

    (engine_args,) = captured
    assert engine_args.prompt_dir == str(tmp_path / "prompts")
    assert engine_args.experiment_max_usd == 0.5 and engine_args.max_revisions == 5
    assert engine_args.datalib_dir == [str(tmp_path / "lib")]


def test_sandbox_packages_reach_the_engine(tmp_path, monkeypatch):
    """--sandbox_package is repeatable and passes through unchanged; absent means None."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    captured = []
    monkeypatch.setattr(run, "run_and_report", captured.append)
    dataset = tmp_path / "d.csv"
    dataset.write_text("a,b\n1,2\n")
    base = ["--model", "openai/gpt-4o", "--n_experiments", "1", "--out_dir", str(tmp_path / "out")]

    easy.cli_main(
        [*base, "--sandbox_package", "rpy2", "--sandbox_package", "lifelines>=0.29", str(dataset)]
    )
    easy.cli_main([*base, str(dataset)])

    assert captured[0].sandbox_package == ["rpy2", "lifelines>=0.29"]
    assert captured[1].sandbox_package is None


def test_the_generator_model_reaches_the_engine(tmp_path, monkeypatch):
    """--generator_model passes through; absent, the engine fills it from --model."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.delenv("AUTODISCOVERY_GENERATOR_MODEL", raising=False)
    captured = []
    monkeypatch.setattr(run, "run_and_report", captured.append)
    dataset = tmp_path / "d.csv"
    dataset.write_text("a,b\n1,2\n")
    base = ["--model", "openai/gpt-4o", "--n_experiments", "1", "--out_dir", str(tmp_path / "out")]

    easy.cli_main([*base, "--generator_model", "openai/gpt-4.1", str(dataset)])
    easy.cli_main([*base, str(dataset)])

    assert captured[0].generator_model == "openai/gpt-4.1"
    assert captured[1].generator_model == "openai/gpt-4o"


def _run_with_metadata(tmp_path, monkeypatch, extra=()):
    """Run the CLI on a prepared context/metadata.json; return (engine args, the metadata the engine read)."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    seen = []

    def capture(engine_args):
        with open(engine_args.dataset_metadata) as f:
            seen.append((engine_args, json.load(f), sorted(os.listdir(engine_args.work_dir))))

    monkeypatch.setattr(run, "run_and_report", capture)
    context = tmp_path / "context"
    (context / "data").mkdir(parents=True)
    (context / "data" / "d.csv").write_text("a,b\n1,2\n")
    given = {
        "name": "study",
        "description": "How the data were collected.",
        "datasets": [
            {
                "name": "data/d.csv",
                "description": "One table.",
                "columns": {"raw": [{"name": "a", "description": "the first column"}]},
            }
        ],
    }
    (context / "metadata.json").write_text(json.dumps(given))
    base = ["--model", "openai/gpt-4o", "--n_experiments", "1", "--out_dir", str(tmp_path / "out")]
    easy.cli_main([*base, "--dataset_metadata", str(context / "metadata.json"), *extra])
    return seen[0]


def test_dataset_metadata_is_used_as_given(tmp_path, monkeypatch):
    """The description and columns are the file's; each dataset is linked and named by its file name."""
    engine_args, metadata, work_files = _run_with_metadata(tmp_path, monkeypatch)

    assert metadata["description"] == "How the data were collected."
    assert metadata["datasets"] == [
        {
            "name": "d.csv",
            "description": "One table.",
            "columns": {"raw": [{"name": "a", "description": "the first column"}]},
        }
    ]
    assert work_files == ["d.csv", "metadata.json"]
    assert engine_args.dataset_metadata_type == "asta"


def test_run_info_flags_apply_to_dataset_metadata(tmp_path, monkeypatch):
    """--intent, --domain and --name are the run's, so they are set on the given metadata."""
    engine_args, metadata, _ = _run_with_metadata(
        tmp_path, monkeypatch, ["--intent", "Look at b.", "--domain", "Botany"]
    )

    assert (metadata["intent"], metadata["domain"], metadata["name"]) == (
        "Look at b.",
        "Botany",
        "study",
    )
    assert engine_args.user_query == "Look at b."


def test_dataset_metadata_excludes_dataset_paths_and_descriptions(tmp_path, monkeypatch, capsys):
    """Naming or describing the datasets twice is a flag error, as is naming none."""
    for extra in (["extra.csv"], ["--description", "x"], ["--dataset_description", "x"]):
        with pytest.raises(SystemExit):
            _run_with_metadata(tmp_path / str(len(extra[0])), monkeypatch, extra)
        assert "already names and describes" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        easy.cli_main(["--model", "openai/gpt-4o", "--n_experiments", "1", "--out_dir", "o"])
    assert "give dataset paths, --input or --dataset_metadata" in capsys.readouterr().err
