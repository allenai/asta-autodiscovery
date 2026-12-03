"""What the context's inputs, OCR records, spend and output directory refuse or tolerate. No model is called."""

import gzip
import json
import os
import sys
from typing import get_args

import pytest
from autodiscovery.context import build, ocr, ocr_records, sort_inputs
from autodiscovery.context.team import TOPIC, BudgetExceeded, Team, Verdict

sys.path.insert(0, os.path.dirname(__file__))
import test_context  # noqa: E402

MODEL, cli, run = test_context.MODEL, test_context.cli, test_context.run
inputs, offline = test_context.inputs, test_context.offline  # its fixtures, used here by name


def names(found, kind):
    return sorted(os.path.basename(p) for p in found[kind])


# ------------------------------------------------------------------ the team: spend, total, bad replies
def test_the_spend_cap_is_over_every_build_in_the_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(
        Team, "call", lambda self, name, reply, prompt: ('{"why": "-", "result": false}', 0.6)
    )
    first = Team(MODEL, str(tmp_path), 1.0)
    first.ask("context_classifier", Verdict, "one")
    again = Team(MODEL, str(tmp_path), 1.0)  # a new command in the same directory
    again.ask("context_classifier", Verdict, "two")
    with pytest.raises(BudgetExceeded, match="every build in this directory"):
        again.ask("context_classifier", Verdict, "three")
    assert again.cost()["usd"] == 0.6 and again.cost()["total_usd"] == 1.2
    replay = Team(MODEL, str(tmp_path), 0.0)
    replay.ask("context_classifier", Verdict, "one")
    assert replay.cost()["usd"] == 0 and replay.cost()["total_usd"] == 1.2


def test_a_call_that_reports_no_cost_warns_once(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        Team, "call", lambda self, name, reply, prompt: ('{"why": "-", "result": false}', 0.0)
    )
    team = Team(MODEL, str(tmp_path), 1.0)
    team.ask("context_classifier", Verdict, "one")
    team.ask("context_classifier", Verdict, "two")
    assert capsys.readouterr().err.count("cannot be enforced") == 1


@pytest.mark.parametrize("bad", ["not json", None, '{"why": "-", "result": "maybe"}'])
def test_a_reply_not_in_shape_is_asked_for_once_more(tmp_path, monkeypatch, bad):
    replies = [bad, '{"why": "-", "result": false}']
    monkeypatch.setattr(Team, "call", lambda self, name, reply, prompt: (replies.pop(0), 0.1))
    team = Team(MODEL, str(tmp_path), 1.0)
    assert team.ask("context_classifier", Verdict, "one") == Verdict(why="-", result=False)
    assert team.cost()["calls"] == 2
    monkeypatch.setattr(Team, "call", lambda self, name, reply, prompt: (bad, 0.1))
    with pytest.raises(RuntimeError, match="context_classifier agent .* twice gave no reply"):
        team.ask("context_classifier", Verdict, "two")
    assert team.cost()["calls"] == 4
    assert team.ask("context_classifier", Verdict, "one") == Verdict(
        why="-", result=False
    )  # the good one was kept


def test_the_topics_a_writer_may_answer_are_the_builds():
    assert set(get_args(TOPIC)) == set(build.TOPICS)


# ------------------------------------------------------------------ sorting the inputs
def test_a_folder_keeps_its_layout_and_hidden_directories_are_not_read(tmp_path):
    src = tmp_path / "scripts"
    for rel in ("pkg/__init__.py", "pkg/sub/__init__.py", "run.R", ".venv/x.py", ".git/hook.py"):
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_text("")
    (src / "node_modules" / "m").mkdir(parents=True)
    (src / "node_modules" / "m" / "a.py").write_text("")
    found = sort_inputs([str(src)])
    assert sorted(found["source"].values()) == [
        "scripts/pkg/__init__.py",
        "scripts/pkg/sub/__init__.py",
        "scripts/run.R",
    ]
    named = sort_inputs([str(src / "pkg" / "sub" / "__init__.py")])
    assert list(named["source"].values()) == ["__init__.py"]


def test_the_same_file_reached_twice_counts_once(tmp_path):
    d = tmp_path / "d"
    d.mkdir()
    (d / "d.csv").write_text("a\n1\n")
    (d / "x.py").write_text("")
    found = sort_inputs([str(d), str(d / "x.py"), str(d / "d.csv")])
    assert sorted(found["source"].values()) == ["d/d.csv", "d/x.py"] and found["data"] == [
        "d/d.csv"
    ]


# ------------------------------------------------------------------ OCR records
def write_gz(path, record):
    with gzip.open(path, "wt") as f:
        json.dump(record, f)


def test_records_that_cannot_be_read_are_skipped_in_a_directory_and_refused_when_named(
    inputs, tmp_path, capsys
):
    d = os.path.dirname(inputs["ocr"])
    with open(os.path.join(d, "torn.json.gz"), "wb") as f:
        f.write(b"\x1f\x8b not a whole gzip")
    write_gz(os.path.join(d, "other.json.gz"), {"pages": []})
    write_gz(os.path.join(d, "failed.json.gz"), {"sha1": "ab", "error": "timeout"})
    found = sort_inputs([d])
    assert names(found, "ocr") == ["report.json.gz"]
    assert capsys.readouterr().err.count("auto-discovery: skipped") == 3
    for bad, why in (
        ("torn", "not a readable OCR record"),
        ("other", "without the PDF's sha1"),
        ("failed", "OCR failed"),
    ):
        with pytest.raises(SystemExit, match=why):
            sort_inputs([os.path.join(d, f"{bad}.json.gz")])
    kept = os.path.join(inputs["out"], "withheld")
    os.makedirs(kept)
    with open(os.path.join(kept, "left.json.gz"), "wb") as f:
        f.write(b"half")
    assert ocr_records(
        inputs["out"], [inputs["pdf"]], [inputs["ocr"]], None
    )  # a torn kept file is passed by


def script(tmp_path, body):
    path = tmp_path / f"ocr-{len(list(tmp_path.glob('ocr-*.sh')))}.sh"
    path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(0o755)
    return str(path)


def test_an_ocr_command_that_fails_leaves_nothing_and_says_so(inputs, tmp_path):
    kept = os.path.join(inputs["out"], "withheld")
    sha1 = build.sha(inputs["pdf"], "sha1")
    cases = [
        (
            script(tmp_path, 'printf "\\037\\213half" > "$2"; exit 1'),
            "failed on .* \\(exit code 1\\)",
        ),
        (str(tmp_path / "no-such-ocr"), "OCR command was not found"),
        (script(tmp_path, 'printf "\\037\\213half" > "$2"'), "gave no record .* not a readable"),
        (script(tmp_path, ": > /dev/null"), "gave no record"),
    ]
    for command, message in cases:
        with pytest.raises(SystemExit, match=message):
            ocr_records(inputs["out"], [inputs["pdf"]], [], command)
        assert os.listdir(kept) == []
    other = tmp_path / "other.json.gz"
    write_gz(other, {"sha1": "0" * 40, "pages": []})
    with pytest.raises(SystemExit, match="OCR record of another PDF"):
        ocr_records(inputs["out"], [inputs["pdf"]], [], script(tmp_path, f'cp "{other}" "$2"'))
    failed = tmp_path / "failed.json.gz"
    write_gz(failed, {"sha1": sha1, "error": "out of memory"})
    with pytest.raises(SystemExit, match="OCR failed for this document: out of memory"):
        ocr_records(inputs["out"], [inputs["pdf"]], [], script(tmp_path, f'cp "{failed}" "$2"'))
    assert os.listdir(kept) == []
    made = ocr_records(
        inputs["out"], [inputs["pdf"]], [], script(tmp_path, f'cp "{inputs["ocr"]}" "$2"')
    )
    assert made == {inputs["pdf"]: os.path.join(kept, sha1 + ".json.gz")} and os.listdir(kept) == [
        sha1 + ".json.gz"
    ]


def test_the_unused_sha1_helper_is_gone():
    assert not hasattr(ocr, "sha1_of")


# ------------------------------------------------------------------ the output directory of a run
def test_a_second_run_in_the_same_directory_is_refused_before_anything(inputs, monkeypatch):
    assert run(inputs).exit_code == 0
    os.makedirs(inputs["run"])
    with open(os.path.join(inputs["run"], "args.json"), "w") as f:
        f.write("{}")
    monkeypatch.setattr(Team, "call", lambda *a: pytest.fail("a model was called"))
    result = cli(
        *("--datalib_dir", inputs["out"], "--out_dir", inputs["run"]),
        *("--n_experiments", "1", "--model", MODEL),
    )
    assert result.exit_code == 2 and "already holds a run: use a new --out_dir" in result.output
