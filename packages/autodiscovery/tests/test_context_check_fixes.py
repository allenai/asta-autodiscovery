"""metadata.json is what AutoDS's own builder writes for each kind of data file the build takes, and the check
checks the shape of what agents read without asta-schema. Each test builds a context with the stand-in model of
test_context.py (no model is called) and runs the check on it."""

import json
import os

import pytest
import test_context
from autodiscovery.context import check
from test_context import MODEL, cli, read

inputs, offline = test_context.inputs, test_context.offline  # its fixtures, here too


def build(inputs, *data):
    """Build the dataset (--context_only) from the fixture's document and OCR record, with `data` as its data."""
    given = [x for p in (inputs["pdf"], inputs["ocr"], *data) for x in ("--input", p)]
    return cli(*given, "--datalib_dir", inputs["out"], "--context_only", "--model", MODEL)


def checked(inputs) -> dict:
    ok = check.main(inputs["out"])
    got = json.loads(read(inputs, ".context/check.json"))
    assert got["ok"] == ok
    return got


def people(path, sep, extra=None):
    """80 people in 4 villages, seen at 2 surveys; some households and ages missing, written as pandas reads
    a missing value (an empty field, NA); `extra` adds a column."""
    head = ["village", "household", "pers", "survey", "age", *([extra] if extra else [])]
    rows = [
        [
            str(v),
            "" if (v, h) == (4, 5) else str(h),
            str(p),
            str(s),
            "NA" if p == 2 and h == 3 else str(20 + h),
            *(["36.8"] if extra else []),
        ]
        for v in range(1, 5)
        for h in range(1, 6)
        for p in range(1, 3)
        for s in range(1, 3)
    ]
    path.write_text("\n".join(sep.join(r) for r in [head, *rows]) + "\n")
    return str(path)


@pytest.mark.parametrize("name, sep", [("people.csv", ","), ("people.tsv", "\t")])
def test_a_delimited_data_file_builds_and_passes_the_check(inputs, tmp_path, name, sep):
    """Its metadata is what AutoDS's own builder writes for it: its name, no description, its column names."""
    result = build(inputs, people(tmp_path / name, sep))
    assert result.exit_code == 0, result.output
    got = checked(inputs)
    assert got["ok"], got["failures"]
    (entry,) = json.loads(read(inputs, "context/metadata.json"))["datasets"]
    assert entry == {
        "name": f"../source/{name}",
        "description": "",
        "columns": {
            "raw": [
                {"name": c, "description": ""}
                for c in ("village", "household", "pers", "survey", "age")
            ]
        },
    }
    assert "measurements" not in got["failures"]


def damage_json(inputs, rel, change):
    path = os.path.join(inputs["out"], rel)
    with open(path) as f:
        x = json.load(f)
    change(x)
    with open(path, "w") as f:
        json.dump(x, f)


def first(change):
    """Change an evidence file's first record."""
    return lambda x: change(next(iter(x["extraction_results"].values()))["extracted_data"][0])


@pytest.mark.parametrize(
    "rel, change",
    [
        ("context/evidence.json", lambda x: x.pop("extraction_results")),
        ("context/evidence.json", lambda x: x.update(theories={"t": {"id": "t"}})),
        ("context/evidence.json", lambda x: x["extraction_schemas"].update(more={})),
        ("context/evidence.json", first(lambda r: r.update(page="1"))),
        ("context/evidence.json", first(lambda r: r.update(uuid="X1"))),
        ("context/evidence.json", first(lambda r: r.update(topic="results"))),
        ("context/evidence.json", first(lambda r: r.update(kind="figure"))),
        ("context/evidence.json", first(lambda r: r.update(score=0.9))),
        ("context/evidence.json", first(lambda r: r.update(text=" "))),
        ("context/evidence.json", first(lambda r: r.pop("section"))),
        ("withheld/evidence.json", first(lambda r: r.pop("char_end"))),
        ("withheld/evidence.json", first(lambda r: r.update(boxes=[[0, 0, 1, 1]]))),
        ("withheld/evidence.json", first(lambda r: r.update(ocr_block=3))),
        ("withheld/papers.json", lambda x: x["paperstore"]["report.pdf"].pop("paper_markdown")),
        ("withheld/results.json", lambda x: x[0].update(marker="0")),
        ("withheld/results.json", lambda x: x[0].pop("text")),
        ("withheld/results.json", lambda x: x[0].update(uuids=[])),
        ("context/metadata.json", lambda x: x.update(description=None)),
        ("context/metadata.json", lambda x: x["datasets"][0].pop("name")),
        ("context/metadata.json", lambda x: x["datasets"][0].update(columns={})),
        (
            "context/metadata.json",
            lambda x: x["datasets"][0].update(columns={"raw": [{"name": 1}]}),
        ),
    ],
)
def test_the_types_check_fails_on_a_damaged_file_without_asta_schema(
    inputs, monkeypatch, rel, change
):
    import builtins

    real = builtins.__import__

    def no_schema(name, *a, **k):  # as where asta-schema is not installed
        if name.startswith("asta_schema"):
            raise ImportError(name)
        return real(name, *a, **k)

    assert build(inputs, inputs["db"]).exit_code == 0
    monkeypatch.setattr(builtins, "__import__", no_schema)
    assert checked(inputs)["failures"]["types"] == []
    damage_json(inputs, rel, change)
    got = checked(inputs)
    assert not got["ok"] and got["failures"]["types"], got["failures"]


def test_a_records_section_may_be_null(inputs):
    assert build(inputs, inputs["db"]).exit_code == 0
    damage_json(
        inputs,
        "context/evidence.json",
        lambda x: [
            r.update(section=None)
            for res in x["extraction_results"].values()
            for r in res["extracted_data"]
        ],
    )
    got = checked(inputs)["failures"]
    assert not any(v for k, v in got.items() if k != "audit"), got
    assert got["audit"] == [["audit", "it did not read context/ as it is now"]]  # rewritten since


def test_a_bare_less_than_sign_in_a_table_is_a_word_not_a_tag():
    block = {
        "block_label": "table",
        "block_content": "<table><tr><td><5 years</td><td>12</td></tr></table>",
    }
    assert check.tokens(block["block_content"]) == ["5", "years", "12"]
    assert check.same(block, "| <5 years | 12 |")
