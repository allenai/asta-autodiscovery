"""What the review of the context build found, each fixed: what reaches context/ unread, what sits beside the
run's data library, picks that name nothing, the description's headings, rebuilding over inputs that live in OUT,
and flags that do not go together. No test calls a model."""

import json
import os
import re
import subprocess
import sys

import pytest
import test_context as tc
from autodiscovery import easy
from autodiscovery import run as engine
from autodiscovery.context import build, check
from autodiscovery.context.team import Team
from test_context import (
    MODEL,
    cli,
    describe_reply,
    description,
    given,
    model,
    read,
    run,
    snippets,
    state,
    stub,
)

inputs, offline = tc.inputs, tc.offline  # test_context's fixtures, here too


def context_text(out: str) -> str:
    return "".join(
        open(os.path.join(r, f)).read()
        for r, _, fs in os.walk(os.path.join(out, "context"))
        for f in fs
        if f.endswith((".md", ".json"))
    )


# ------------------------------------------------------------------ A1: a heading is shown unless it states a result
def test_a_heading_is_a_records_section_and_one_that_states_a_result_is_left_out(
    inputs, monkeypatch
):
    """The heading above a record is its section in context/evidence.json; the classifier reads each heading
    alone, and one that states a result is left out of context/ (kept in withheld/)."""
    assert run(inputs).exit_code == 0
    got = state(inputs)["snippets"]
    assert (got["E1"]["section"], got["E4"]["section"]) == ("METHODS", "LIMITATIONS")
    assert snippets(inputs)["E1"]["section"] == "METHODS"

    def answer(name, reply, prompt):
        if reply.__name__ == "Verdict" and "one heading of a document" in prompt:
            hit = "LIMITATIONS" in prompt
            return {
                "why": "names the finding that ages were wrong" if hit else "a topic",
                "result": hit,
            }
        return model(name, reply, prompt)

    monkeypatch.setattr(Team, "call", stub(answer))
    out = inputs["out"]
    inputs["out"] = out + "-2"
    assert run(inputs).exit_code == 0
    assert snippets(inputs)["E4"]["section"] is None and "LIMITATIONS" not in context_text(
        inputs["out"]
    )
    assert tc.held(inputs)["E4"]["section"] == "LIMITATIONS"
    removed = state(inputs)["summary"]["headings"]["removed"]
    assert removed == [
        {
            "text": "LIMITATIONS",
            "why": "names the finding that ages were wrong",
            "stage": "classifier pass 1",
        }
    ]
    assert check.main(inputs["out"])


# ------------------------------------------------------------------ A2: the run gets copies on their own
def test_the_run_is_given_context_and_source_side_by_side_and_the_helper_finds_the_data(
    inputs, monkeypatch
):
    """Where the agents run (the work directory, with each data library dir at its path), the code that came
    with the data, in source/ as delivered, finds the data unedited and with no environment variable set.
    Nothing of withheld/ or .context/ is one .. away. No model is called."""
    seen = {}

    def capture(args):
        dirs = args.datalib_dir
        with open(args.dataset_metadata) as f:
            metadata = json.load(f)
        seen["files"] = {
            os.path.basename(d): sorted(
                os.path.relpath(os.path.join(r, f), d) for r, _, fs in os.walk(d) for f in fs
            )
            for d in dirs
        }  # as given
        scripts = os.path.join(dirs[1], "kano_project", "scripts")
        helper = subprocess.run(  # as an agent's code would, from its work directory
            [
                sys.executable,
                "-B",
                "-c",
                f"import sys; sys.path.insert(0, {scripts!r}); import loader; print(loader.people())",
            ],
            cwd=args.work_dir,
            env={},
            capture_output=True,
            text=True,
        )
        seen.update(
            dirs=dirs,
            beside=sorted(os.listdir(os.path.dirname(dirs[0]))),
            data=os.path.realpath(os.path.join(args.work_dir, metadata["datasets"][0]["name"])),
            helper=helper.stdout.strip() or helper.stderr,
        )

    monkeypatch.setattr(engine, "run_and_report", capture)
    result = cli(
        *given(inputs), "--out_dir", inputs["run"], "--n_experiments", "1", "--model", MODEL
    )
    assert result.exit_code == 0, result.output
    dirs, out = seen["dirs"], os.path.realpath(inputs["out"])
    assert [os.path.basename(d) for d in dirs] == ["context", "source"]
    assert len({os.path.dirname(d) for d in dirs}) == 1  # side by side, by their names
    assert not any(
        os.path.realpath(d).startswith(out) for d in dirs
    )  # copies, not the dataset itself
    assert seen["beside"] == ["context", "source"]  # no withheld/ or .context/
    assert seen["files"]["source"] == [
        "kano_project/data/kano.db",
        "kano_project/scripts/loader.py",
    ]
    assert seen["helper"] == "60"  # ../data/kano.db from scripts/, as the project shipped it
    data = os.path.join(dirs[1], "kano_project", "data", "kano.db")
    assert seen["data"] == os.path.realpath(data)  # the dataset the run reads, too
    assert not os.path.exists(os.path.dirname(dirs[0]))  # removed once the run ends
    assert os.path.isfile(os.path.join(inputs["out"], "context", "metadata.json"))  # the record


# ------------------------------------------------------------------ A3: picks that name nothing are ignored
def test_bracketed_ids_are_read_a_block_picked_twice_is_one_snippet_and_strays_are_ignored(
    inputs, monkeypatch
):
    def answer(name, reply, prompt):
        got = model(name, reply, prompt)
        if reply.__name__ == "Picks":
            first = got["picks"][0]
            got["picks"] += [
                {"id": f"[{first['id']}]", "topic": first["topic"]},
                {"id": "9-9-9", "topic": "codebook"},
            ]
        return got

    monkeypatch.setattr(Team, "call", stub(answer))
    result = run(inputs)
    assert result.exit_code == 0, result.output
    got = state(inputs)
    assert sorted(got["snippets"]) == ["E1", "E2", "E3", "E4", "E5"]
    assert check.main(inputs["out"])


# ------------------------------------------------------------------ A5, B5: the description's headings, brackets
def test_the_descriptions_headings_are_written_by_code_whatever_the_model_calls_them(
    inputs, monkeypatch
):
    def answer(name, reply, prompt):
        if reply.__name__ != "Description":
            return model(name, reply, prompt)
        got = describe_reply()
        got["sections"][0]["heading"] = "Spraying cut prevalence by 80%"
        got["sections"][1]["heading"] = "Sources"
        got["sections"][2]["sentences"].append(
            {"text": "Ages [as reported] were rounded.", "cites": ["E4"]}
        )
        got["sections"].append(
            {"heading": "Extra", "sentences": [{"text": "More.", "cites": ["E1"]}]}
        )
        return got

    monkeypatch.setattr(Team, "call", stub(answer))
    result = run(inputs)
    assert result.exit_code == 0, result.output
    text = description(inputs)
    assert re.findall(r"(?m)^## (.*)$", text) == [*build.SECTIONS, "Sources", build.ALL]
    assert "80%" not in text and "Extra" not in text and "More." not in text
    assert "Ages as reported were rounded. [E4]" in text
    assert state(inputs)["summary"]["description"]["sections_given"] == 4
    assert check.main(inputs["out"])
    assert json.loads(read(inputs, ".context/check.json"))["counts"]["description_sentences"] == 6


def test_a_missing_section_is_left_empty(inputs, monkeypatch):
    def answer(name, reply, prompt):
        got = model(name, reply, prompt)
        if reply.__name__ == "Description":
            got["sections"] = got["sections"][:1]
        return got

    monkeypatch.setattr(Team, "call", stub(answer))
    assert run(inputs).exit_code == 0
    text = description(inputs)
    assert re.findall(r"(?m)^## (.*)$", text) == [*build.SECTIONS, "Sources", build.ALL]


# ------------------------------------------------------------------ D1: the same inputs, from inside the dataset
def test_an_input_that_lives_in_the_dataset_is_the_same_input(inputs):
    assert run(inputs).exit_code == 0
    db = os.path.join(inputs["out"], "source", "kano_project", "data", "kano.db")
    before = os.stat(db)
    inputs["project"] = os.path.join(inputs["out"], "source", "kano_project")  # the copy it made
    result = run(inputs)
    assert result.exit_code == 0 and "used as it is" in result.output, result.output
    after = os.stat(db)
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)


# ------------------------------------------------------------------ A6, A7, F2, F3: flags
@pytest.mark.parametrize(
    "extra, message",
    [
        ([], "--input needs a data file"),
        (
            ["--input", "d.db", "--description", "x"],
            "give no --description or --dataset_description",
        ),
        (
            ["--input", "d.db", "--dataset_description", "x"],
            "give no --description or --dataset_description",
        ),
        (["--input", "d.db", "--backend", "modal"], "--backend modal cannot"),
    ],
)
def test_input_flags_that_cannot_work_are_errors_before_anything_is_built(
    tmp_path, capsys, monkeypatch, extra, message
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "x.pdf").write_bytes(b"%PDF")
    (tmp_path / "d.db").write_bytes(b"")
    argv = [
        *("--model", MODEL, "--out_dir", "out", "--n_experiments", "1"),
        *("--input", "x.pdf", "--datalib_dir", "data/x"),
    ]
    with pytest.raises(SystemExit) as done:
        easy.cli_main([*argv, *extra])
    assert done.value.code == 2 and message in capsys.readouterr().err
    assert not (tmp_path / "out").exists() and not (tmp_path / "data").exists()


def test_n_experiments_says_when_it_is_required():
    assert "required unless --context_only" in " ".join(easy.build_parser().format_help().split())
