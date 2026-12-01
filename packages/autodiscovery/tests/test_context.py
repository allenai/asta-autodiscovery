"""auto-discovery --input with a stand-in for the model: a small document (its OCR record), a small database
and a helper script go in; the context, what is withheld, the check and the page come out. No test calls a
model: `Team.call`, the one place that would, is replaced."""

import collections
import contextlib
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import threading
from pathlib import Path

import pytest
from autodiscovery import context as context_pkg
from autodiscovery import easy, report
from autodiscovery import run as engine
from autodiscovery.context import build, check, ocr, page, sort_inputs
from autodiscovery.context.team import (
    CLASSIFIER,
    PRICING,
    WRITER,
    BudgetExceeded,
    Flags,
    Team,
    Verdict,
)

MODEL = "openai/gpt-4o"
AUDIT_MODEL = "anthropic/claude-sonnet-5-5"  # the default auditor for an OpenAI model
RESULT = "Parasite prevalence was 42% in the wet season."
LATE_RESULT = "Density rose sharply after the rains."
GONE = "Infection rose sharply in the first wet season."  # a block that is only a result
E1_TEXT = (
    f"Villages were visited every ten weeks. {RESULT} A thick blood film was read for 200 fields."
)
TITLE = "The Kano Valley Survey of Malaria"
PAGES = [
    [
        ("doc_title", TITLE),
        ("header", "Running head"),
        ("paragraph_title", "METHODS"),
        ("text", E1_TEXT),
        (
            "text",
            f"Eight clusters of villages were followed. {LATE_RESULT} Clusters were at least 5 km apart.",
        ),
        ("text", GONE),
        (
            "table",
            "<table><tr><th>Code</th><th>Meaning</th></tr><tr><td>1</td><td>resident</td></tr><tr><td>2</td><td>visitor</td></tr></table>",
        ),
        ("number", "12"),
    ],
    [
        ("paragraph_title", "LIMITATIONS"),
        ("text", "Ages were estimated and may be wrong by several years."),
        ("text", "We thank the field teams for their work."),
    ],
]
TOPIC = {"text": "sampling_design", "table": "codebook"}
# the snippets, in topic order then document order: E1 (RESULT inside), E2 (LATE_RESULT inside), E3 (only GONE),
# E4 ages, E5 the table


def passages(prompt: str) -> list[tuple[str, str, str]]:
    """(block id, label, text) for each passage a writer's prompt shows."""
    return re.findall(
        r"(?ms)^\[(\d+-\d+-\d+)\] \((\w+), page \d+\)\n(.*?)(?=\n\n\[\d+-\d+-\d+\] \(|\Z)", prompt
    )


def judged(prompt: str) -> str:
    """The passage or sentence a classifier's prompt asks about."""
    return re.search(r"\n(?:PASSAGE|SENTENCE)\n(.*)\Z", prompt, re.S).group(1)


def numbered_sentences(prompt: str) -> list[tuple[int, str]]:
    """(number, sentence) for each numbered sentence of a classifier's passage."""
    return [(int(n), t) for n, t in re.findall(r"(?m)^<(\d+)> (.*)$", judged(prompt))]


def says_a_result(text: str) -> bool:
    return "prevalence was" in text or "rose sharply" in text


def describe_reply(extra: list[dict] | None = None) -> dict:
    return {
        "sections": [
            {
                "heading": "Where the data come from",
                "sentences": [
                    {"text": "The records come from village surveys.", "cites": ["E1"]},
                    {"text": "Made up.", "cites": ["E999"]},
                    {"text": "Says where it comes from without a source.", "cites": []},
                    {"text": "Clusters were followed.", "cites": ["E3"]},  # E3 has no text left
                    *(extra or []),
                ],
            },
            {
                "heading": "How they were collected",
                "sentences": [
                    *(
                        {
                            "text": f"Villages were visited every ten weeks in round {i}.",
                            "cites": ["E1"],
                        }
                        for i in range(3)
                    ),
                    {"text": LATE_RESULT, "cites": ["E1"]},
                ],
            },
            {
                "heading": "Known gaps and cautions",
                "sentences": [{"text": "Ages were estimated.", "cites": ["E4"]}],
            },
        ]
    }


def model(name: str, reply: type, prompt: str) -> dict:
    """What the stand-in answers. The writer picks every text and table block but the thanks; the classifier
    names each sentence with 'prevalence was' or 'rose sharply' (and says so of such a sentence of the
    description); the auditor quotes any such text it is shown; the description cites E1 and E4, and has a
    sentence that cites nothing real, one that cites nothing, one that cites a snippet with no text left, and
    the late result.
    """
    if (name, reply.__name__) == ("context_writer", "Picks"):
        return {
            "picks": [
                {"id": i, "topic": TOPIC[label]}
                for i, label, text in passages(prompt)
                if label in TOPIC and "thank" not in text
            ]
        }
    if (name, reply.__name__) == ("context_classifier", "Flags"):
        return {
            "results": [
                {"sentence": n, "why": "a prevalence"}
                for n, t in numbered_sentences(prompt)
                if says_a_result(t)
            ]
        }
    if (name, reply.__name__) == ("context_classifier", "Verdict"):
        hit = says_a_result(judged(prompt))
        return {"why": "a prevalence" if hit else "about the data", "result": hit}
    if (name, reply.__name__) == ("context_auditor", "Audit"):
        return {
            "findings": [
                {"where": "?", "quote": q, "why": "a result"}
                for q in (RESULT, LATE_RESULT)
                for _ in range(prompt.count(q))
            ]
        }
    if (name, reply.__name__) == ("context_writer", "Description"):
        return describe_reply()
    raise AssertionError(f"unexpected call: {name} {reply.__name__}")


def stub(answer=model, usd=0.2, seen=None):
    """A `Team.call` that answers with `answer` and costs `usd`, recording (name, prompt) in `seen`."""

    def call(self, name, reply, prompt):
        if seen is not None:
            seen.append((name, prompt))
        return json.dumps(answer(name, reply, prompt)), usd

    return call


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    """No test downloads the page's libraries, and none reaches a model."""

    def no_network(url):
        raise OSError("offline")

    monkeypatch.setattr(page, "CACHE", str(tmp_path / "cache"))
    monkeypatch.setattr(page, "_fetch", no_network)
    monkeypatch.setattr(Team, "call", stub())
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.delenv("AUTODISCOVERY_OCR_COMMAND", raising=False)


@pytest.fixture
def inputs(tmp_path):
    """A PDF (any bytes: only its SHA-1 is used), its OCR record, and the data as a project delivered them: a
    folder with a database (with its own codebook) in data/ and a helper in scripts/ that finds it at ../data/."""
    src = tmp_path / "src"
    project = src / "kano_project"
    (project / "data").mkdir(parents=True)
    (project / "scripts").mkdir()
    pdf = src / "report.pdf"
    pdf.write_bytes(b"%PDF-1.4 not a real one")
    record = {
        "sha1": hashlib.sha1(pdf.read_bytes()).hexdigest(),
        "pages": [
            {
                "res": {
                    "width": 1000,
                    "height": 1400,
                    "parsing_res_list": [
                        {
                            "block_id": k,
                            "block_label": label,
                            "block_content": text,
                            "block_bbox": [100, 100 + 150 * k, 900, 220 + 150 * k],
                        }
                        for k, (label, text) in enumerate(blocks)
                    ],
                }
            }
            for blocks in PAGES
        ],
    }
    with gzip.open(src / "report.json.gz", "wt") as f:
        json.dump(record, f)
    db = sqlite3.connect(project / "data" / "kano.db")
    db.executescript("""
        create table meta_table (id integer, tablename text);
        create table meta_field (id integer, field text, description text, table_id integer);
        create table search_person (village integer, pers integer, survey integer, age integer);
        insert into meta_table values (1, 'person');
        insert into meta_field values (1, 'age', 'Age in years, estimated', 1);
    """)
    db.executemany(
        "insert into search_person values (?, ?, ?, ?)",
        [(v, p, s, 20 + p) for v in (1, 2) for p in range(10) for s in range(3)],
    )
    db.commit()
    db.close()
    (project / "scripts" / "loader.py").write_text(
        "import sqlite3\nfrom pathlib import Path\n"
        "DB = Path(__file__).resolve().parent.parent / 'data' / 'kano.db'\n"
        "def people():\n    return sqlite3.connect(DB).execute('select count(*) from search_person').fetchone()[0]\n"
    )
    return {
        "out": str(tmp_path / "ws" / "data" / "kano"),  # the dataset folder
        "run": str(tmp_path / "ws" / "runs" / "r1"),
        "pdf": str(pdf),
        "ocr": str(src / "report.json.gz"),
        "db": str(project / "data" / "kano.db"),
        "project": str(project),
    }


class Result:
    def __init__(self, exit_code, output):
        self.exit_code, self.output = exit_code, output


def cli(*args):
    """Run `auto-discovery`: its exit code and everything it printed."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            easy.cli_main(list(args))
            code = 0
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
            out.write("" if isinstance(e.code, int) or e.code is None else str(e.code))
    return Result(code, out.getvalue())


def given(inputs):
    """The PDF, its OCR record, the helper code and the database, as --input; the dataset folder."""
    return [
        *(x for k in ("pdf", "ocr", "project") for x in ("--input", inputs[k])),
        "--datalib_dir",
        inputs["out"],
    ]


def run(inputs, *extra, max_usd="20"):
    """Build the dataset (--context_only) in inputs["out"], WORKSPACE/data/kano."""
    return cli(
        *given(inputs), "--context_only", "--model", MODEL, "--context_max_usd", max_usd, *extra
    )


def read(inputs, rel):
    with open(os.path.join(inputs["out"], rel)) as f:
        return f.read()


def records(store: dict) -> dict:
    """A TheoryStore's records, by uuid."""
    return {
        r["uuid"]: r for res in store["extraction_results"].values() for r in res["extracted_data"]
    }


def snippets(inputs):
    """The records of context/evidence.json, by uuid: what agents read, as masked."""
    return records(json.loads(read(inputs, "context/evidence.json")))


def held(inputs):
    """The records of withheld/evidence.json, by uuid: verbatim, with where each is."""
    return records(json.loads(read(inputs, "withheld/evidence.json")))


def description(inputs):
    """The description every agent reads: metadata.json's."""
    return json.loads(read(inputs, "context/metadata.json"))["description"]


def summary(inputs):
    """The description's summary: all of it before All snippets."""
    return description(inputs).split(f"\n## {build.ALL}\n")[0]


def results(inputs):
    return {i["id"]: i for i in json.loads(read(inputs, "withheld/results.json"))}


def state(inputs):
    return json.loads(read(inputs, ".context/build.json"))


def context_text(out: str) -> str:
    """Every text file of data/context/, as an agent could read it."""
    return "".join(
        open(os.path.join(r, f)).read()
        for r, _, fs in os.walk(os.path.join(out, "context"))
        for f in fs
        if f.endswith((".md", ".json"))
    )


def calls_and_replays(result):
    return tuple(
        map(int, re.search(r"\((\d+) model calls, (\d+) replayed", result.output).groups())
    )


# a first build's calls: the picks (1); the classifier over the snippets, 5 then the 4 with text left (9); over the
# two headings (2); the description (1); the classifier over its 6 sentences that cite what is in context/, then
# the 5 left (11); the audit (1)
FIRST_CALLS = 25
MARK = build.MARK


# ------------------------------------------------------------------ the build
def test_the_dataset_folder_holds_what_a_run_is_given_and_what_it_is_not(inputs):
    result = run(inputs)
    assert result.exit_code == 0, result.output
    root = inputs["out"]  # WORKSPACE/data/kano
    # no lib/; page.js is the dataset's part of the workspace page, written after the build
    assert sorted(os.listdir(root)) == [".context", "context", "page.js", "source", "withheld"]
    # the data as delivered: the project folder under its own name, data and code side by side
    assert sorted(
        os.path.relpath(os.path.join(r, f), os.path.join(root, "source"))
        for r, _, fs in os.walk(os.path.join(root, "source"))
        for f in fs
    ) == ["kano_project/data/kano.db", "kano_project/scripts/loader.py"]
    ctx = os.path.join(root, "context")
    assert sorted(os.listdir(ctx)) == [
        "README.md",
        "evidence.json",
        "metadata.json",
    ]  # no context.md
    assert {i["topic"] for i in snippets(inputs).values()} == {"sampling_design", "codebook"}
    meta = json.loads(read(inputs, "context/metadata.json"))
    assert meta["name"] == "kano" and meta["description"].startswith("# kano\n")
    (entry,) = meta["datasets"]
    # a dataset is named by its path from metadata.json: the data are beside context/
    assert entry["name"] == "../source/kano_project/data/kano.db"
    assert os.path.normpath(os.path.join(ctx, entry["name"])) == os.path.join(
        root, "source", "kano_project", "data", "kano.db"
    )
    # what AutoDS's own builder writes for a database: its name and an empty description, nothing measured
    assert entry == {"name": "../source/kano_project/data/kano.db", "description": ""}
    assert sorted(meta) == ["datasets", "description", "name"]
    assert f"dataset: {inputs['out']}" in result.output
    assert not os.path.exists(inputs["run"])  # no run: --context_only
    hashes = json.loads(read(inputs, ".context/inputs.json"))
    assert sorted(hashes["files"]) == [
        "ocr/report.json.gz",
        "source/kano_project/data/kano.db",
        "source/kano_project/scripts/loader.py",
        "withheld/report.pdf",
    ]
    identity = json.loads(read(inputs, ".context/identity.json"))
    assert identity["inputs"] == hashes["hash"]
    assert (identity["context_model"], identity["context_audit_model"]) == (MODEL, AUDIT_MODEL)
    assert sorted(identity["prompts"]) == [
        "context_auditor",
        "context_classifier",
        "context_writer",
    ]
    assert len(identity["code"]) == 64


def test_snippets_are_the_documents_words_with_results_marked(inputs):
    run(inputs)
    store = json.loads(read(inputs, "context/evidence.json"))
    assert store["theories"] == {} and list(store["extraction_schemas"]) == ["extraction-schema-1"]
    slots = [s["name"] for s in store["extraction_schemas"]["extraction-schema-1"]["schema"]]
    assert slots == ["text", "kind", "topic", "page", "section"]
    (result,) = store["extraction_results"].values()  # one per document
    assert (result["paper_id"], result["extraction_schema_id"]) == (
        "report.pdf",
        "extraction-schema-1",
    )
    got = snippets(inputs)
    assert sorted(got) == ["E1", "E2", "E3", "E4", "E5"]
    assert got["E1"] == {
        "uuid": "E1",
        "text": f"Villages were visited every ten weeks. {MARK} A thick blood film was read for 200 fields.",
        "kind": "body",
        "topic": "sampling_design",
        "page": 1,
        "section": "METHODS",
    }
    assert got["E3"]["text"] == MARK  # nothing but a result: the mark alone
    assert got["E4"]["text"] == "Ages were estimated and may be wrong by several years."
    assert got["E5"]["kind"] == "table"
    assert got["E5"]["text"].splitlines()[0] == "| Code | Meaning |"  # a table, as Markdown
    texts = " ".join(i["text"] for i in got.values())
    assert (
        "Running head" not in texts and "thank the field teams" not in texts and TITLE not in texts
    )
    everything = context_text(inputs["out"])
    assert RESULT not in everything and LATE_RESULT not in everything and GONE not in everything
    assert (
        "Eight clusters of villages were followed." in everything
    )  # the rest of the snippet stays


def test_results_json_holds_each_removed_sentence_with_where_it_was(inputs):
    run(inputs)
    got = results(inputs)
    start = E1_TEXT.index(RESULT)
    assert got["R1"] == {  # a theorizer EvidenceRef: the reason, and the record it came from
        "text": "a prevalence",
        "uuids": ["E1"],
        "id": "R1",
        "sentence": RESULT,
        "stage": "classifier pass 1",
        "marker": 0,  # the first mark in E1's text
        "char_start": start,
        "char_end": start + len(RESULT),
    }
    assert (got["R2"]["sentence"], got["R2"]["uuids"], got["R2"]["marker"]) == (
        LATE_RESULT,
        ["E2"],
        0,
    )
    assert (got["R3"]["sentence"], got["R3"]["uuids"], got["R3"]["marker"]) == (GONE, ["E3"], 0)
    # the verbatim record, and where it is in its paper's text
    e1 = held(inputs)["E1"]
    assert e1["text"] == E1_TEXT and e1["text"][start : start + len(RESULT)] == RESULT
    assert (e1["section"], e1["ocr_block"], e1["page"]) == ("METHODS", "1-1-3", 1)
    assert [len(b.split()) for b in e1["boxes"]] == [4]
    papers = json.loads(read(inputs, "withheld/papers.json"))
    paper = papers["paperstore"]["report.pdf"]
    assert paper["title"] == TITLE and papers["paperstore_lut"] == {TITLE: "report.pdf"}
    assert paper["paper_markdown"].startswith("## page 1\n\n")
    assert paper["paper_markdown"][e1["char_start"] : e1["char_end"]] == E1_TEXT
    assert "## page 2\n\nLIMITATIONS" in paper["paper_markdown"]
    assert "Running head" not in paper["paper_markdown"]  # page furniture
    # withheld/ is the document, its OCR record and the build's three files, and nothing else
    record = build.sha(inputs["pdf"], "sha1") + ".json.gz"
    assert sorted(os.listdir(os.path.join(inputs["out"], "withheld"))) == sorted(
        ["report.pdf", record, "evidence.json", "papers.json", "results.json"]
    )
    st = state(inputs)
    assert [(r["id"], r["snippet"], r["stage"]) for r in st["removed"]] == [
        ("R1", "E1", "classifier pass 1"),
        ("R2", "E2", "classifier pass 1"),
        ("R3", "E3", "classifier pass 1"),
    ]
    assert st["summary"]["passes"] == [
        {"pass": 1, "read": 5, "removed": 3},
        {
            "pass": 2,
            "read": 4,
            "removed": 0,
        },  # those with text left, read again; it ends on a clean pass
    ]
    assert (st["summary"]["snippets"], st["summary"]["emptied"]) == (4, 1)
    assert sorted(st["snippets"]) == ["E1", "E2", "E3", "E4", "E5"]
    assert st["dataset"]["titles"] == {"report.pdf": TITLE}


def test_two_removed_sentences_side_by_side_share_one_mark(inputs, monkeypatch):
    def answer(name, reply, prompt):
        got = model(name, reply, prompt)
        if reply is Flags and "Eight clusters" in prompt:
            got["results"] = [{"sentence": n, "why": "-"} for n in (1, 2)]
        return got

    monkeypatch.setattr(Team, "call", stub(answer))
    assert run(inputs).exit_code == 0
    assert snippets(inputs)["E2"]["text"] == f"{MARK} Clusters were at least 5 km apart."
    from_e2 = [r for r in results(inputs).values() if r["uuids"] == ["E2"]]
    assert [(r["sentence"], r["marker"]) for r in from_e2] == [
        ("Eight clusters of villages were followed.", 0),
        (LATE_RESULT, 0),
    ]


def test_each_snippet_is_read_alone_with_its_sentences_numbered(inputs, monkeypatch):
    seen = []
    monkeypatch.setattr(Team, "call", stub(seen=seen))
    run(inputs)
    asked = [p for n, p in seen if n == "context_classifier" and "\nPASSAGE\n" in p]
    assert len(asked) == 9
    first = next(p for p in asked if "Villages were visited" in p)
    assert (
        '(text, page 1, under the heading "METHODS")' in first
    )  # where it sits, for the model only
    assert (
        judged(first)
        == f"<1> Villages were visited every ten weeks.\n<2> {RESULT}\n<3> A thick blood film was read for 200 fields."
    )
    again = [p for p in asked if "Villages were visited" in p][1]
    assert f"<2> {MARK}" in again  # what is removed shows as the mark


def test_a_later_pass_catches_what_the_first_missed(inputs, monkeypatch):
    """The classifier misses the late result the first time it reads it; the second pass finds it."""
    reads = collections.Counter()
    lock = threading.Lock()

    def answer(name, reply, prompt):
        if reply is Flags and LATE_RESULT in prompt:
            with lock:
                reads[prompt] += 1
                first = reads[prompt] == 1
            if first:
                return {"results": []}
        return model(name, reply, prompt)

    monkeypatch.setattr(Team, "call", stub(answer))
    result = run(inputs)
    assert result.exit_code == 0, result.output
    st = state(inputs)
    assert st["summary"]["passes"] == [
        {"pass": 1, "read": 5, "removed": 2},
        {"pass": 2, "read": 4, "removed": 1},
        {"pass": 3, "read": 4, "removed": 0},
    ]
    assert results(inputs)["R2"]["stage"] == "classifier pass 2"
    assert LATE_RESULT not in context_text(inputs["out"])


def snippet_of(n: int) -> dict:
    block = {"label": "text", "page": 1, "text": " ".join(f"Item {i}." for i in range(n))}
    return {
        "id": "E1",
        "block": block,
        "topic": "measurement",
        "sentences": build.sentences(block),
        "removed": {},
    }


def test_the_loop_goes_on_past_any_round_count_while_flags_come(tmp_path, monkeypatch):
    """Each pass names one more sentence, the first still shown: the loop goes on until a pass names none
    (here, until nothing is left), with no bound but the spend."""

    def call(self, name, reply, prompt):
        left = [n for n, t in numbered_sentences(prompt) if t != MARK]
        return json.dumps({"results": [{"sentence": left[0], "why": "-"}] if left else []}), 0.01

    monkeypatch.setattr(Team, "call", call)
    s = snippet_of(12)
    log, ignored = build.classify(Team(MODEL, str(tmp_path / "llm"), 100.0), [s])
    assert [p["removed"] for p in log] == [1] * 12  # twelve passes, past the old cap of six
    assert {n: stage for n, (_, stage) in s["removed"].items()} == {
        n: f"classifier pass {n}" for n in range(1, 13)
    }
    assert ignored == 0 and not build.has_text(s)


def test_a_pass_that_names_nothing_ends_the_loop(tmp_path, monkeypatch):
    monkeypatch.setattr(
        Team, "call", lambda *a: ('{"results": [{"sentence": 9, "why": "?"}]}', 0.01)
    )
    s = snippet_of(2)
    log, ignored = build.classify(Team(MODEL, str(tmp_path), 1.0), [s])
    assert (log, ignored, s["removed"]) == ([{"pass": 1, "read": 1, "removed": 0}], 1, {})


def test_each_pass_is_a_fresh_reply_and_a_rerun_replays_them(tmp_path, monkeypatch):
    """Snippet A is named in pass 1, so pass 2 runs; B's text is the same in pass 2 as in pass 1, and is asked
    again, not replayed: it is named the second time it is read."""
    seen = collections.Counter()

    def call(self, name, reply, prompt):
        seen[prompt] += 1
        hit = "Alpha" in prompt and seen[prompt] == 1 or "Beta" in prompt and seen[prompt] == 2
        return json.dumps({"results": [{"sentence": 1, "why": "-"}] if hit else []}), 0.01

    def two():
        a, b = snippet_of(2), snippet_of(2)
        a["block"]["text"], b["block"]["text"] = "Alpha one. Alpha two.", "Beta one. Beta two."
        for s in (a, b):
            s["sentences"] = build.sentences(s["block"])
        return [a, b]

    monkeypatch.setattr(Team, "call", call)
    first = two()
    log = build.classify(Team(MODEL, str(tmp_path), 1.0), first)
    assert log[0] == [
        {"pass": 1, "read": 2, "removed": 1},
        {"pass": 2, "read": 2, "removed": 1},  # B, the same text as in pass 1: a fresh reply
        {"pass": 3, "read": 2, "removed": 0},
    ]
    monkeypatch.setattr(Team, "call", lambda *a: pytest.fail("a model was called"))
    again = two()
    assert build.classify(Team(MODEL, str(tmp_path), 0.0), again) == log
    assert [s["removed"] for s in again] == [s["removed"] for s in first]


def test_the_spend_cap_stops_the_loop_and_a_rerun_with_more_resumes_it(inputs, monkeypatch):
    """At the cap the build stops with a message, is never taken for a clean pass, and runs nothing; the same
    command with a higher cap replays what was paid for and finishes."""
    seen = []
    monkeypatch.setattr(Team, "call", stub(seen=seen))
    stopped = run(inputs, max_usd="1.6")  # the picks and the classifier's first pass, then the cap
    assert stopped.exit_code == 4, stopped.output
    assert (
        "stopped at the spend cap" in stopped.output and "nothing was run on it" in stopped.output
    )
    assert "check" not in stopped.output and not os.path.exists(
        os.path.join(inputs["out"], "index.html")
    )
    assert not os.path.exists(os.path.join(inputs["out"], ".context", "build.json"))
    assert not os.path.exists(os.path.join(inputs["out"], "context", "context.md"))
    paid = len(seen)
    assert 2 <= paid < FIRST_CALLS
    resumed = run(inputs)
    assert resumed.exit_code == 0, resumed.output
    assert calls_and_replays(resumed) == (FIRST_CALLS - paid, paid)
    assert state(inputs)["summary"]["passes"][-1]["removed"] == 0


def test_the_cap_is_checked_before_each_call(tmp_path, monkeypatch):
    monkeypatch.setattr(
        Team, "call", lambda self, name, reply, prompt: ('{"why": "-", "result": false}', 0.6)
    )
    team = Team(MODEL, str(tmp_path), 1.0)
    no = Verdict(why="-", result=False)
    assert team.ask("context_classifier", Verdict, "one") == no
    assert team.ask("context_classifier", Verdict, "two", stage="other") == no
    with pytest.raises(BudgetExceeded):
        team.ask("context_classifier", Verdict, "three")
    assert team.ask("context_classifier", Verdict, "one") == no  # kept: free
    assert team.cost() == {
        "model": MODEL,
        "audit_model": AUDIT_MODEL,
        "usd": 1.2,
        "total_usd": 1.2,
        "calls": 2,
        "cached_calls": 1,
        "max_usd": 1.0,
        "stages": {
            "context_classifier": {"usd": 0.6, "calls": 1, "cached_calls": 1},
            "other": {"usd": 0.6, "calls": 1, "cached_calls": 0},
        },
        "by_model": {  # the stand-in reports no tokens
            MODEL: {
                "calls": 2,
                "prompt_tokens": 0,
                "cached_prompt_tokens": 0,
                "cache_write_tokens": 0,
                "completion_tokens": 0,
                "usd_reported": 1.2,
                "usd": 0.0,
            }
        },
        "pricing": PRICING,
    }


# ------------------------------------------------------------------ the description
def test_the_description_cites_snippets_by_id_and_drops_what_cites_nothing_in_context(inputs):
    run(inputs)
    text = description(inputs)
    assert text.startswith(
        "# kano\n\n## Where the data come from\n\nThe records come from village surveys. [E1]\n"
    )
    assert "Villages were visited every ten weeks in round 0. [E1] Villages" in text
    assert "## Known gaps and cautions\n\nAges were estimated. [E4]" in text
    assert "Made up" not in text and "E999" not in text and "without a source" not in text
    assert "Clusters were followed" not in text  # it cites E3, which has no text left
    assert (
        summary(inputs)
        .rstrip()
        .endswith("Any sentence of a passage that reports a result has been removed.")
    )
    assert state(inputs)["summary"]["description"]["uncited_dropped"] == 3


def test_a_description_sentence_that_states_a_result_is_caught(inputs):
    run(inputs)
    assert LATE_RESULT not in description(inputs)
    summary = state(inputs)["summary"]["description"]
    assert summary["removed"] == [
        {
            "sentence": "S2.4",
            "text": LATE_RESULT,
            "why": "a prevalence",
            "stage": "classifier pass 1",
        }
    ]
    assert summary["passes"] == [
        {"pass": 1, "read": 6, "flagged": 1},
        {"pass": 2, "read": 5, "flagged": 0},
    ]
    assert all(r["uuids"][0].startswith("E") for r in results(inputs).values())  # snippets' only


def test_the_writer_sees_the_snippets_as_masked_and_not_those_with_no_text_left(
    inputs, monkeypatch
):
    seen = []
    monkeypatch.setattr(Team, "call", stub(seen=seen))
    run(inputs)
    (prompt,) = [p for n, p in seen if "Write a short description" in p]
    assert "[E1]" in prompt and "[E2]" in prompt and "[E3]" not in prompt
    assert RESULT not in prompt and LATE_RESULT not in prompt and MARK in prompt


# ------------------------------------------------------------------ the final audit
def test_the_audit_reads_everything_agents_get_with_a_model_of_another_provider(
    inputs, monkeypatch
):
    seen = []
    monkeypatch.setattr(Team, "call", stub(seen=seen))
    assert run(inputs).exit_code == 0
    (prompt,) = [p for n, p in seen if n == "context_auditor"]
    for s in snippets(inputs).values():  # every record, in the description as agents read it
        assert f"[{s['uuid']}]" + ("\n" if s["kind"] == "table" else " ") + s["text"] in prompt
    assert "[description]\n" + summary(inputs).split("\n\n")[0] in prompt
    assert "\n[headings]\nLIMITATIONS\nMETHODS\n" in prompt
    got = state(inputs)["audit"]
    assert (got["model"], got["rounds"], got["unlocated"]) == (
        AUDIT_MODEL,
        [{"round": 1, "parts": 1, "flags": 0, "removed": 0}],
        [],
    )
    assert sorted(got["read"]) == ["evidence.json", "metadata.json"]
    assert Team(MODEL, "x", 1).models["context_auditor"] == AUDIT_MODEL
    assert Team(AUDIT_MODEL, "x", 1).models["context_auditor"].startswith("openai/")


def test_what_the_audit_quotes_is_removed_and_it_reads_everything_again(inputs, monkeypatch):
    """The classifier lets the late result through, every time; the auditor quotes it, in E2 and in the
    description: both are removed, and its second reading is clean. The build passes."""

    def answer(name, reply, prompt):
        if reply is Flags:
            return {
                "results": [
                    {"sentence": n, "why": "-"}
                    for n, t in numbered_sentences(prompt)
                    if "prevalence was" in t or t == GONE
                ]
            }
        if reply is Verdict:
            return {"why": "-", "result": False}
        return model(name, reply, prompt)

    monkeypatch.setattr(Team, "call", stub(answer))
    result = run(inputs)
    assert result.exit_code == 0, result.output
    audit = state(inputs)["audit"]
    assert audit["rounds"] == [
        {"round": 1, "parts": 1, "flags": 2, "removed": 2},
        {"round": 2, "parts": 1, "flags": 0, "removed": 0},
    ]
    assert audit["unlocated"] == []
    assert LATE_RESULT not in context_text(inputs["out"])
    late = next(r for r in results(inputs).values() if r["sentence"] == LATE_RESULT)
    assert (late["uuids"], late["marker"], late["stage"]) == (["E2"], 0, "audit round 1")
    assert snippets(inputs)["E2"]["text"] == (
        f"Eight clusters of villages were followed. {MARK} Clusters were at least 5 km apart."
    )
    dropped = state(inputs)["summary"]["description"]["removed"]
    assert [(d["text"], d["stage"]) for d in dropped] == [(LATE_RESULT, "audit round 1")]
    assert check.main(inputs["out"])


def test_an_audit_quote_found_nowhere_fails_the_build_before_the_page(inputs, monkeypatch):
    def answer(name, reply, prompt):
        if name == "context_auditor":
            return {
                "findings": [{"where": "E1", "quote": "Nothing like this is in it.", "why": "?"}]
            }
        return model(name, reply, prompt)

    monkeypatch.setattr(Team, "call", stub(answer))
    result = run(inputs)
    assert result.exit_code == 3, result.output
    assert "not found in what it read" in result.output and "check audit" in result.output
    assert not os.path.exists(os.path.join(inputs["out"], "index.html"))
    assert [f["quote"] for f in state(inputs)["audit"]["unlocated"]] == [
        "Nothing like this is in it."
    ]


def test_a_quote_is_removed_everywhere_it_is_word_for_word():
    """Found on Garki: a description sentence the auditor quoted was also a snippet's sentence, word for word;
    both are removed, not only where the auditor said it was."""
    s = snippet_of(3)
    sections = {"S1": [("Item 1.", ["E1"])]}
    assert build.locate("Item 1.", "description", {"E1": s}, sections, {}) == [
        ("description", "S1", 1),
        ("snippet", "E1", 2),
    ]


def test_a_description_sentence_citing_only_a_snippet_the_audit_emptied_is_dropped(
    inputs, monkeypatch
):
    """Found on Garki: the audit emptied a snippet a description sentence still cited."""
    ages = "Ages were estimated and may be wrong by several years."

    def answer(name, reply, prompt):
        if name == "context_auditor":
            return {
                "findings": [{"where": "E4", "quote": ages, "why": "-"}] if ages in prompt else []
            }
        return model(name, reply, prompt)

    monkeypatch.setattr(Team, "call", stub(answer))
    result = run(inputs)
    assert result.exit_code == 0, result.output
    assert snippets(inputs)["E4"]["text"] == MARK and "[E4]" not in summary(inputs)
    dropped = state(inputs)["summary"]["description"]["removed"]
    assert ("Ages were estimated.", "audit round 1") in [(d["text"], d["stage"]) for d in dropped]
    assert check.main(inputs["out"])


def test_an_audit_quote_is_found_across_a_mark_and_in_a_shortened_form():
    s = snippet_of(4)
    s["removed"] = {2: ("-", "x")}
    found = build.locate(f"Item 0. {MARK} Item 2.", "E1", {"E1": s}, {}, {})
    assert found == [("snippet", "E1", 1), ("snippet", "E1", 3)]
    assert build.locate("Item 3", "[E1]", {"E1": s}, {}, {}) == [("snippet", "E1", 4)]
    sections = {"S1": [("Sprays cut bites by half.", ["E1"])]}
    quote = "Sprays cut bites by half. [E1]"
    assert build.locate(quote, "context.md", {"E1": s}, sections, {}) == [("description", "S1", 1)]
    assert build.locate("Not there at all, anywhere.", "E1", {"E1": s}, sections, {}) == []


def test_a_long_context_is_audited_in_parts_every_part(inputs, monkeypatch):
    seen = []
    monkeypatch.setattr(Team, "call", stub(seen=seen))
    monkeypatch.setattr(build, "AUDIT_CHARS", 200)
    assert run(inputs).exit_code == 0
    parts = [p for n, p in seen if n == "context_auditor"]
    assert len(parts) == state(inputs)["audit"]["rounds"][0]["parts"] > 2
    assert all(f"(part {i} of {len(parts)})" in "".join(parts) for i in range(1, len(parts) + 1))


@pytest.mark.parametrize(
    "audit_model, message",
    [
        ("openai/gpt-4o-mini", "must be of another provider"),
        ("gpt-4o", "missing a provider"),
    ],
)
def test_an_audit_model_of_the_same_provider_is_a_flag_error(inputs, audit_model, message):
    result = run(inputs, "--context_audit_model", audit_model)
    assert result.exit_code != 0 and message in result.output
    assert not os.path.exists(inputs["out"])


def test_the_audit_model_flag_is_used(inputs):
    model_name = "anthropic/claude-haiku-5"
    assert run(inputs, "--context_audit_model", model_name).exit_code == 0
    assert state(inputs)["audit"]["model"] == model_name


def test_there_is_no_round_setting(inputs):
    result = run(inputs, "--max_review_rounds", "3")
    assert result.exit_code == 2 and "unrecognized arguments: --max_review_rounds" in result.output
    assert "max_review_rounds" not in easy.build_parser().format_help()
    assert "bounds the context's review" in " ".join(easy.build_parser().format_help().split())


# ------------------------------------------------------------------ the rest of the build
def test_code_that_came_with_the_data_is_in_source_as_delivered_and_works_unedited(inputs):
    """source/ is the project byte for byte, its code beside its data as shipped: the helper finds ../data/ with
    no settings and no edits. The README speaks of it only generically."""
    run(inputs)
    root = inputs["out"]
    assert (
        read(inputs, "source/kano_project/scripts/loader.py")
        == Path(inputs["project"], "scripts", "loader.py").read_text()
    )
    got = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            "import sys; sys.path.insert(0, 'source/kano_project/scripts'); import loader; "
            "print(loader.people())",
        ],
        cwd=root,
        env={},
        capture_output=True,
        text=True,
        check=True,
    )
    assert got.stdout.strip() == "60"
    readme = read(inputs, "context/README.md")
    assert "`../source/`: the data as delivered" in readme
    assert "`kano_project/data/kano.db`" in readme
    assert "Any code in it came with the data: using it is optional" in readme
    assert "never by an absolute path of the working directory" in readme
    assert "lib/" not in readme and "environment" not in readme and "override" not in readme


def write_prompts(tmp_path, files):
    d = tmp_path / "prompts"
    d.mkdir(exist_ok=True)
    for f in d.iterdir():
        f.unlink()
    for name, text in files.items():
        (d / name).write_text(text)
    return str(d)


def test_prompt_dir_changes_the_context_agents_and_their_cached_replies(tmp_path, monkeypatch):
    """A changed prompt is a new cache key: that agent's replies are asked for again, the others' kept."""
    system, calls = {}, []

    def call(self, name, reply, prompt):
        system[name] = self._agent(name, reply).system_message  # the AG2 agent, as it is built
        calls.append(name)
        return json.dumps({"why": "-", "result": False}), 0.01

    monkeypatch.setattr(Team, "call", call)
    cache = str(tmp_path / "llm")
    Team(MODEL, cache, 1.0).ask("context_classifier", Verdict, "one")
    Team(MODEL, cache, 1.0).ask("context_writer", Verdict, "one")
    assert calls == ["context_classifier", "context_writer"]
    prompts = write_prompts(tmp_path, {"context_classifier.md": "Flag every date.\n"})
    system.clear()
    Team(MODEL, cache, 1.0, prompts).ask("context_classifier", Verdict, "one")
    Team(MODEL, cache, 1.0, prompts).ask("context_writer", Verdict, "one")  # kept
    assert system == {"context_classifier": f"{CLASSIFIER}\n\nFlag every date."}
    write_prompts(tmp_path, {"context_writer.replace.md": "Only this."})
    assert Team(MODEL, cache, 1.0, prompts).prompts["context_writer"] == "Only this."
    assert Team(MODEL, str(tmp_path / "c"), 1.0).prompts["context_writer"] == WRITER


def test_context_prompts_leave_the_experiment_agents_alone(tmp_path):
    from autodiscovery.agents import get_agents

    prompts = write_prompts(
        tmp_path,
        {"context_writer.md": "x", "context_auditor.md": "z", "experiment_reviewer.md": "y"},
    )
    agents = get_agents(
        str(tmp_path / "work"), model_name=MODEL, vision_model=MODEL, prompt_dir=prompts
    )
    assert "context_writer" not in agents and "context_auditor" not in agents
    assert agents["experiment_reviewer"].system_message.endswith("\n\ny")


# ------------------------------------------------------------------ money and resuming
def test_the_same_inputs_again_use_the_dataset_as_it_is_and_others_are_refused(inputs, monkeypatch):
    first = run(inputs)
    calls, replayed = calls_and_replays(first)
    assert calls == FIRST_CALLS and f"dataset: ${0.2 * calls:.2f} (" in first.output
    assert "classifier (snippets) $1.80" in first.output and "auditor $0.20" in first.output
    before = read(inputs, "context/metadata.json")
    monkeypatch.setattr(Team, "call", lambda *a: pytest.fail("a model was called"))
    again = run(inputs, max_usd="0")
    assert again.exit_code == 0, again.output
    assert "was built from these inputs, the same way: used as it is" in again.output
    assert read(inputs, "context/metadata.json") == before
    with open(inputs["db"], "ab") as f:
        f.write(b"\0")  # other data
    other = run(inputs)
    assert (
        other.exit_code == 1
        and "was built from other inputs (source/kano_project/data/kano.db differ)" in other.output
    )
    assert "give the dataset a new name" in other.output
    assert read(inputs, "context/metadata.json") == before


@pytest.mark.parametrize(
    "extra, says",
    [
        (
            ["--context_audit_model", "anthropic/claude-haiku-5"],
            f"built with a different audit model: {AUDIT_MODEL} (now anthropic/claude-haiku-5)",
        ),
        (
            ["--context_model", "openai/gpt-4o-mini"],
            "built with a different context model: openai/gpt-4o (now openai/gpt-4o-mini)",
        ),
        ("prompts", "prompts changed: context_classifier"),
    ],
)
def test_a_dataset_built_another_way_is_refused_and_left_as_it_is(
    inputs, tmp_path, monkeypatch, extra, says
):
    """The same inputs with another model or prompt would silently keep the old results: refused, and the
    dataset is not touched."""
    assert run(inputs).exit_code == 0
    before = read(inputs, "context/metadata.json")
    if extra == "prompts":
        extra = ["--prompt_dir", write_prompts(tmp_path, {"context_classifier.md": "Also dates."})]
    monkeypatch.setattr(Team, "call", lambda *a: pytest.fail("a model was called"))
    other = run(inputs, *extra)
    assert other.exit_code == 1, other.output
    assert says in other.output and "give the dataset a new name" in other.output
    assert read(inputs, "context/metadata.json") == before
    # the same settings as before still use it as it is
    assert "used as it is" in run(inputs).output


def test_a_dataset_built_by_other_build_code_is_refused(inputs):
    assert run(inputs).exit_code == 0
    edit(inputs, ".context/identity.json", '"code": "', '"code": "0')
    other = run(inputs)
    assert other.exit_code == 1 and "another version of the context-build code" in other.output


def test_a_dataset_built_before_identities_is_refused_to_a_build_but_runs_can_use_it(
    inputs, monkeypatch
):
    assert run(inputs).exit_code == 0
    os.remove(os.path.join(inputs["out"], ".context", "identity.json"))
    other = run(inputs)
    assert other.exit_code == 1, other.output
    assert "built before builds recorded how they were built" in other.output
    seen = capture_run(monkeypatch)
    result = cli(
        *("--datalib_dir", inputs["out"], "--out_dir", inputs["run"]),
        *("--intent", "Q", "--n_experiments", "1", "--model", MODEL),
    )
    assert result.exit_code == 0 and len(seen) == 1, result.output


def test_a_dataset_of_the_snippets_layout_is_still_checked_and_given_to_a_run(inputs, monkeypatch):
    """A dataset built before evidence.json (context/snippets.json, results.json in the snippet-search shape) is
    checked by the check of then, and a run with no --input can still use it."""
    root = Path(__file__).parent / "fixtures" / "snippets-layout"
    shutil.copytree(root, inputs["out"])
    assert check.main(inputs["out"]), read(inputs, ".context/check.json")
    seen = capture_run(monkeypatch)
    result = cli(
        *("--datalib_dir", inputs["out"], "--out_dir", inputs["run"]),
        *("--intent", "Q", "--n_experiments", "1", "--model", MODEL),
    )
    assert result.exit_code == 0 and len(seen) == 1, result.output


def test_context_only_writes_the_workspace_page_after_the_check(inputs, monkeypatch):
    """The page of the workspace that holds data/<name>, once the dataset is built and checked
    (page.write_workspace comes from the workspace page's branch: a stand-in here)."""
    written = []

    def write_workspace(root):
        written.append((root, check.main(inputs["out"])))
        return os.path.join(root, "index.html")

    monkeypatch.setattr(page, "write_workspace", write_workspace, raising=False)
    result = run(inputs)
    assert result.exit_code == 0, result.output
    workspace = os.path.dirname(os.path.dirname(inputs["out"]))
    assert written == [(workspace, True)] and f"page: {workspace}/index.html" in result.output

    def fails(root):
        raise OSError("read-only")

    monkeypatch.setattr(page, "write_workspace", fails, raising=False)
    again = run(inputs)  # used as it is, and the page is written again: a failure is only a warning
    assert again.exit_code == 0 and "the workspace page was not written: read-only" in again.output


def test_a_folder_that_is_no_dataset_is_not_built_over(inputs):
    os.makedirs(inputs["out"])
    open(os.path.join(inputs["out"], "notes.txt"), "w").close()
    result = run(inputs)
    assert result.exit_code == 1 and "is not empty and is no dataset built here" in result.output


def test_the_spend_cap_stops_before_a_call(inputs):
    result = run(inputs, max_usd="0")
    assert result.exit_code == 4 and "stopped at the spend cap" in result.output
    result = run(inputs, max_usd="0.3")  # two calls fit under the cap, then it stops; they are kept
    assert result.exit_code == 4
    resumed = run(inputs)
    assert resumed.exit_code == 0 and calls_and_replays(resumed)[1] >= 2


def test_a_pdf_needs_an_ocr_record_or_a_command(inputs, tmp_path):
    base = [
        *("--input", inputs["pdf"], "--input", inputs["db"]),
        *("--datalib_dir", inputs["out"], "--context_only", "--model", MODEL),
    ]
    result = cli(*base)
    assert result.exit_code == 1 and "has no OCR record" in result.output
    maker = tmp_path / "ocr.sh"
    maker.write_text(f'#!/bin/sh\ncp "{inputs["ocr"]}" "$2"\n')
    maker.chmod(0o755)
    result = cli(*base, "--ocr_command", str(maker))
    assert result.exit_code == 0, result.output


# ------------------------------------------------------------------ the check
def edit(inputs, rel, old, new):
    text = read(inputs, rel)
    assert old in text
    with open(os.path.join(inputs["out"], rel), "w") as f:
        f.write(text.replace(old, new))


def damage_json(rel, change):
    """Change the JSON file `rel` of the dataset with `change`."""

    def damage(i):
        path = os.path.join(i["out"], rel)
        with open(path) as f:
            x = json.load(f)
        change(x)
        with open(path, "w") as f:
            json.dump(x, f)

    return damage


def damage_results(change):
    """Change withheld/results.json's items with `change`."""
    return damage_json("withheld/results.json", change)


def first_record(rel, change):
    """Change the first record of an evidence file with `change`."""
    return damage_json(
        rel, lambda x: change(next(iter(x["extraction_results"].values()))["extracted_data"][0])
    )


CITED = "round 1. [E1]"


@pytest.mark.parametrize(
    "damage, failed",
    [
        (
            lambda i: edit(i, "context/evidence.json", "every ten weeks", "every nine weeks"),
            "evidence",
        ),
        (  # a removed sentence put back where its mark was
            first_record("context/evidence.json", lambda r: r.update(text=E1_TEXT)),
            "evidence",
        ),
        (first_record("context/evidence.json", lambda r: r.update(text=E1_TEXT)), "withheld"),
        (first_record("withheld/evidence.json", lambda r: r.update(char_start=0)), "evidence"),
        (first_record("withheld/evidence.json", lambda r: r.update(page=2)), "evidence"),
        (first_record("withheld/evidence.json", lambda r: r.update(boxes=["0 0 2 1"])), "evidence"),
        (first_record("context/evidence.json", lambda r: r.update(section="RESULTS")), "evidence"),
        (first_record("context/evidence.json", lambda r: r.update(uuid="E9")), "evidence"),
        (damage_results(lambda d: d[0].update(sentence="Prevalence was 41%.")), "withheld"),
        (damage_results(lambda d: d[0].update(marker=3)), "evidence"),  # E1 has one mark
        (damage_results(lambda d: d[0].update(char_start=0)), "evidence"),
        (damage_results(lambda d: d[0].update(uuids=["E9"])), "withheld"),
        (damage_results(lambda d: d.pop()), "evidence"),  # its mark no longer accounted for
        (damage_results(lambda d: d[0].update(id="E9")), "types"),
        (damage_results(lambda d: d[0].pop("stage")), "types"),
        (damage_results(lambda d: d[0].update(text=" ")), "types"),  # no reason
        (damage_json("withheld/papers.json", lambda x: x.pop("paperstore")), "types"),
        (first_record("context/evidence.json", lambda r: r.update(page="1")), "types"),
        (first_record("context/evidence.json", lambda r: r.update(char_start=1)), "types"),
        (
            lambda i: open(os.path.join(i["out"], "withheld", "notes.md"), "w").close(),
            "files",
        ),
        (
            lambda i: edit(
                i,
                "context/README.md",
                "read-only",
                f"Eight clusters of villages were followed. {RESULT} Read-only",
            ),
            "withheld",
        ),
        (
            lambda i: edit(i, "context/README.md", "read-only", TITLE + ". Read-only"),
            "withheld",
        ),
        (lambda i: edit(i, "context/metadata.json", "round 0.", "round zero."), "audit"),
        (
            lambda i: edit(
                i,
                ".context/build.json",
                '"unlocated": []',
                '"unlocated": [{"where": "E1", "quote": "x", "why": "y"}]',
            ),
            "audit",
        ),
        (  # E3 is only the mark: nothing to cite
            lambda i: edit(i, "context/metadata.json", "estimated. [E4]", "estimated. [E3]"),
            "citations",
        ),
        (
            lambda i: edit(i, "context/metadata.json", CITED, CITED.replace("[E1]", "[E99]")),
            "citations",
        ),
        (  # the last sentence of a section, uncited
            lambda i: edit(i, "context/metadata.json", "estimated. [E4]", "estimated."),
            "citations",
        ),
        (  # a record missing from All snippets
            lambda i: edit(i, "context/metadata.json", "[E4] Ages were", "Ages were"),
            "citations",
        ),
        (  # a record in All snippets as it is not masked
            lambda i: edit(
                i, "context/metadata.json", "[E4] Ages were estimated", "[E4] Ages were guessed"
            ),
            "citations",
        ),
        (  # a record twice
            lambda i: edit(
                i,
                "context/metadata.json",
                "[E3] ",
                "[E4] Ages were estimated and may be wrong by several years.\\n\\n[E3] ",
            ),
            "citations",
        ),
        (
            lambda i: open(os.path.join(i["out"], "context", "notes.txt"), "w").close(),
            "files",
        ),
        (  # a withheld file copied where a run can read it
            lambda i: shutil.copyfile(
                os.path.join(i["out"], "withheld", "results.json"),
                os.path.join(i["out"], "source", "notes.json"),
            ),
            "files",
        ),
        (  # a way from what a run is given into withheld/
            lambda i: os.symlink(
                os.path.join(i["out"], "withheld"),
                os.path.join(i["out"], "source", "w"),
            ),
            "files",
        ),
        (lambda i: os.makedirs(os.path.join(i["out"], "extra")), "files"),
        (  # source/ is what came in, byte for byte
            lambda i: edit(
                i, "source/kano_project/scripts/loader.py", "import sqlite3", "import os, sqlite3"
            ),
            "files",
        ),
        (lambda i: open(os.path.join(i["out"], "source", "added.txt"), "w").close(), "files"),
        (
            lambda i: os.remove(
                os.path.join(i["out"], "source", "kano_project", "scripts", "loader.py")
            ),
            "files",
        ),
        (  # a document in source/: no PDF or OCR record there
            lambda i: shutil.copyfile(i["pdf"], os.path.join(i["out"], "source", "report.pdf")),
            "files",
        ),
        (
            lambda i: edit(
                i,
                "context/metadata.json",
                '"name": "../source/kano_project/data/kano.db"',
                '"name": "../withheld/report.pdf"',
            ),
            "files",
        ),
        (
            lambda i: os.symlink(i["db"], os.path.join(i["out"], "source", "link.db")),
            "files",
        ),
    ],
)
def test_the_check_fails_on(inputs, damage, failed):
    assert run(inputs).exit_code == 0
    damage(inputs)
    assert not check.main(inputs["out"])
    got = json.loads(read(inputs, ".context/check.json"))
    assert not got["ok"] and got["failures"][failed], got["failures"]


def test_the_check_passes_what_the_build_wrote(inputs):
    run(inputs)
    assert check.main(inputs["out"])
    got = json.loads(read(inputs, ".context/check.json"))
    assert got["counts"] == {
        "records": 5,
        "removed": 3,
        "description_sentences": 5,
    }
    assert got["failures"]["types"] == [] and got["failures"]["audit"] == []


def test_the_datasets_page_beside_its_folders_passes_the_check(inputs):
    """data/<name>/page.js, the dataset's part of the workspace page, which the page writes."""
    run(inputs)
    Path(inputs["out"], "page.js").write_text("window.DATASET = {};\n")
    assert check.main(inputs["out"])
    Path(inputs["out"], "page.js").unlink()
    Path(inputs["out"], "page.js").mkdir()
    assert not check.main(inputs["out"])


def test_the_files_validate_as_their_theorizer_types(inputs):
    """With asta-schema installed (the suite runs with --with-editable ~/workspace/asta-schema), each file is
    its theorizer type."""
    schema = pytest.importorskip("asta_schema.theorizer")
    from pydantic import TypeAdapter

    run(inputs)
    for rel in ("context/evidence.json", "withheld/evidence.json"):
        store = schema.TheoryStore.model_validate_json(read(inputs, rel))
        (result,) = store.extraction_results.values()
        assert result.paper_id == "report.pdf" and [r["uuid"] for r in result.extracted_data] == [
            f"E{n}" for n in range(1, 6)
        ]
    schema.PaperStoreFile.model_validate_json(read(inputs, "withheld/papers.json"))
    refs = TypeAdapter(list[schema.EvidenceRef]).validate_json(
        read(inputs, "withheld/results.json")
    )
    assert [r.uuids for r in refs] == [["E1"], ["E2"], ["E3"]]


def test_a_failed_check_stops_the_command_before_the_page(inputs, monkeypatch):
    """A document's title, here in the description, is withheld like a result."""
    title = [{"text": f"{TITLE} visited villages.", "cites": ["E1"]}]
    monkeypatch.setattr(
        Team,
        "call",
        stub(
            lambda n, r, p: describe_reply(title) if r.__name__ == "Description" else model(n, r, p)
        ),
    )
    result = run(inputs)
    assert result.exit_code == 3 and "check withheld     FAILED (1)" in result.output
    assert not os.path.exists(os.path.join(inputs["out"], "index.html"))


# ------------------------------------------------------------------ the page
# The workspace's page, WORKSPACE/index.html, over the dataset this build wrote (inputs["out"], WORKSPACE/data/kano)
# and a run on it (inputs["run"], WORKSPACE/runs/r1). The page reads whichever of the build's formats is there: the
# evidence (context/evidence.json) or, before it, snippets.json.


def workspace(inputs):
    return os.path.dirname(os.path.dirname(inputs["out"]))


def page_data(inputs):
    """What the workspace's page shows, put together as its shell does: runs/index.js, each run's page.js and each
    dataset's page.js."""
    root = workspace(inputs)

    def calls(path):
        out = {}
        with open(path) as f:
            for line in f:
                m = re.fullmatch(
                    r"window\.AUTODISCOVERY_PAGE&&AUTODISCOVERY_PAGE\.(\w+)\((.*)\);",
                    line.rstrip("\n"),
                )
                out[m[1]] = json.loads(m[2])
        return out

    index = calls(os.path.join(root, "runs", "index.js"))["index"]
    files, datasets = [{"path": "runs", "kind": "runs"}], {}
    for entry in index["runs"]:
        if os.path.isfile(os.path.join(root, "runs", entry["slug"], "page.js")):
            files += calls(os.path.join(root, "runs", entry["slug"], "page.js"))["run"]["files"]
    for name in index["datasets"]:
        d = dict(calls(os.path.join(root, "data", name, "page.js"))["dataset"])
        files += d.pop("files")
        datasets[name] = d
    with open(os.path.join(root, "index.html")) as f:
        shell = json.loads(
            re.search(r'<script type="application/json" id="data">(.*?)</script>', f.read(), re.S)
            .group(1)
            .replace("<\\/", "</")
        )
    return {
        "home": index["home"],
        "runs": index["runs"],
        "datasets": datasets,
        "files": files,
        "libs": shell["libs"],
    }


def add_run(inputs):
    """What a run on the dataset writes in its --out_dir that the page reads: the viewer, its data, a figure, and
    which dataset it used."""
    report_dir = os.path.join(inputs["run"], "report")
    os.makedirs(os.path.join(report_dir, "figures"))
    with open(os.path.join(report_dir, "figures", "f.svg"), "w") as f:
        f.write("<svg xmlns='http://www.w3.org/2000/svg'/>")
    with open(os.path.join(report_dir, "index.html"), "w") as f:
        f.write("<!doctype html><title>viewer</title><body></body>")
    run_data = {
        "run": {
            "name": "kano run",
            "status": "SUCCEEDED",
            "run_metadata": {
                "intent": "Who carries parasites?",
                "n_experiments": 1,
                "domain": "Malaria",
            },
        },
        "experiments": [
            {
                "id_in_run": 1,
                "hypothesis": "H",
                "prior": 0.5,
                "posterior": 0.9,
                "surprise": 0.4,
                "is_surprising": True,
                "analysis": "Ages are estimated [E4], so bins are wide [P2].",
                "experiment_plan": {"objective": "O", "steps": ["a", "b"]},
                "code": "print(1)",
                "code_output": "1",
                "review": "Fine.",
                "rich_outputs": [{"x-report-figure-url": "figures/f.svg"}],
            }
        ],
    }
    with open(os.path.join(report_dir, "data.js"), "w") as f:
        f.write("window.AUTODISCOVERY_REPORT = " + json.dumps(run_data) + ";")
    context_pkg.record_dataset(inputs["run"], inputs["out"])


def test_the_page_is_one_file_holding_the_dataset_and_its_runs(inputs):
    assert run(inputs).exit_code == 0
    add_run(inputs)
    assert page.write(inputs["run"]) == os.path.join(workspace(inputs), "index.html")
    data = page_data(inputs)
    paths = [f["path"] for f in data["files"]]
    ctx = "data/kano/context"
    given = next(f for f in ("evidence.json", "snippets.json") if f"{ctx}/{f}" in paths)
    assert paths[0] == "runs" and {
        f"{ctx}/metadata.json",
        f"{ctx}/README.md",
        "data/kano/source/kano_project/data/kano.db/search_person",
        "data/kano/source/kano_project/scripts/loader.py",
        "data/kano/withheld/results.json",
        "data/kano/withheld/report.pdf",
        "runs/r1/experiments",
        "runs/r1/intent.md",
    } <= set(paths)
    assert paths.count("data/kano/withheld/report.pdf") == 1 and not any(
        p.startswith("runs/r1/data") for p in paths
    )
    table = next(f for f in data["files"] if f["path"].endswith("kano.db/search_person"))
    assert (table["kind"], table["count"], len(table["rows"]), table["columns"]) == (
        "table",
        60,
        40,
        ["village", "pers", "survey", "age"],
    )
    cards = data["datasets"]["kano"]["cards"]
    e1 = cards["E1"]
    assert (e1["kind"], e1["file"], e1["topic"], e1["page"], e1["pdf"]) == (
        "snippet",
        f"{ctx}/{given}",
        "sampling_design",
        1,
        "data/kano/withheld/report.pdf",
    )
    assert e1["boxes"] and all(len(b) == 4 for b in e1["boxes"])
    # what its mark shows when a person opens it: the sentence, why, and what flagged it
    assert [(r["id"], r["text"]) for r in e1["removed"]] == [("R1", RESULT)]
    assert cards["R1"]["kind"] == "removed" and cards["R1"]["snippet"] == "E1"
    reader = data["datasets"]["kano"]["reader"]
    assert [(r["id"], r["excerpt"]) for r in reader["results"]] == [
        ("R1", "E1"),
        ("R2", "E2"),
        ("R3", "E3"),
    ]
    assert reader["sources"]["report.pdf"]["label"]
    assert reader["cites"]["E1"]["span"][1] - reader["cites"]["E1"]["span"][0] == len(E1_TEXT)
    # what the run's experiments cite (pink) and what the description's summary cites (green)
    assert data["runs"][0]["uses"] == {"E4": [1], "P2": [1]}
    assert data["datasets"]["kano"]["cited"]["E1"] >= 1
    with open(os.path.join(workspace(inputs), "index.html")) as f:
        html = f.read()
    assert (
        "<script src" not in html and html.count("cdnjs.cloudflare.com") == 2
    )  # its own script inlined


def test_a_run_on_the_dataset_becomes_files(inputs):
    run(inputs)
    add_run(inputs)
    page.write(inputs["run"])
    out = inputs["run"]
    assert sorted(os.listdir(os.path.join(out, "experiments", "1"))) == [
        "code.py",
        "figure-1.svg",
        "findings.md",
        "output.txt",
        "plan.md",
        "review.md",
        "summary.md",
    ]
    with open(os.path.join(out, "intent.md")) as f:
        assert f.read() == "# Intent\n\nWho carries parasites?\n"
    with open(os.path.join(out, "settings.json")) as f:
        assert json.load(f) == {"domain": "Malaria", "n_experiments": 1}
    data = page_data(inputs)
    paths = [f["path"] for f in data["files"]]
    assert paths[:2] == ["runs", "runs/r1/experiments"]
    assert [p.split("/")[-1] for p in paths if p.startswith("runs/r1/experiments/1/")] == [
        "summary.md",
        "findings.md",
        "figure-1.svg",
        "plan.md",
        "code.py",
        "output.txt",
        "review.md",
    ]
    assert [
        {k: v for k, v in r.items() if k not in ("updated", "paths")} for r in data["runs"]
    ] == [
        {
            "slug": "r1",
            "name": "kano run",
            "status": "Succeeded",
            "experiments": 1,
            "dataset": "kano",
            "uses": {"E4": [1], "P2": [1]},
        }
    ]
    with open(os.path.join(out, "report", "graph.html")) as f:  # the viewer's copy, with links.js
        viewer = f.read()
    assert "autodiscovery:open" in viewer and viewer.endswith("</script>\n</body>")
    assert next(f for f in data["files"] if f["path"].endswith("experiments/1/figure-1.svg")) == {
        "path": "runs/r1/experiments/1/figure-1.svg",
        "kind": "image",
        "src": "runs/r1/experiments/1/figure-1.svg",  # where it is on disk, from the page
    }


def test_a_run_whose_dataset_has_changed_since_is_listed_and_not_shown(inputs, capsys):
    run(inputs)
    add_run(inputs)
    page.write(inputs["run"])
    assert any(f["path"].startswith("runs/r1/") for f in page_data(inputs)["files"])
    with open(
        os.path.join(inputs["out"], "source", "kano_project", "scripts", "loader.py"), "a"
    ) as f:
        f.write("# a line the run never saw\n")
    page.write(inputs["run"])
    data = page_data(inputs)
    assert data["runs"][0]["changed"] is True
    assert not any(f["path"].startswith("runs/r1/") for f in data["files"])
    assert "has changed since the run r1 used it" in capsys.readouterr().err


def test_the_report_writes_the_workspace_page_as_the_run_goes(inputs, tmp_path, monkeypatch):
    bare = tmp_path / "bare"
    bare.mkdir()
    report.generate_report(str(bare), "RUNNING")
    assert not (bare / "index.html").exists()  # no dataset: only the run's own report
    run(inputs)
    add_run(inputs)
    monkeypatch.setattr(report, "_page_written", {})
    index = os.path.join(workspace(inputs), "index.html")
    report.generate_report(inputs["run"], "RUNNING")
    assert (
        os.path.isfile(index) and page_data(inputs)["runs"][0]["status"] == "Running"
    )  # as its report says
    os.remove(index)
    report.generate_report(inputs["run"], "SUCCEEDED")
    assert os.path.isfile(index) and page_data(inputs)["home"] == "r1"
    assert not os.path.exists(os.path.join(inputs["run"], "index.html"))  # no page of its own


def test_the_pages_of_the_layout_before_are_removed(inputs):
    run(inputs)
    add_run(inputs)
    runs_index = os.path.join(workspace(inputs), "runs", "index.html")
    with open(runs_index, "w") as f:
        f.write(page.MADE_BY)
    with open(os.path.join(inputs["run"], "index.html"), "w") as f:
        f.write(page.MADE_BY)
    page.write(inputs["run"])
    assert not os.path.exists(runs_index) and not os.path.exists(
        os.path.join(inputs["run"], "index.html")
    )


def fake_tarball(files: dict) -> bytes:
    body = io.BytesIO()
    with tarfile.open(fileobj=body, mode="w:gz") as tar:
        for name, text in files.items():
            info = tarfile.TarInfo(f"package/{name}")
            info.size = len(text)
            tar.addfile(info, io.BytesIO(text))
    return body.getvalue()


def test_the_page_libraries_are_fetched_once_checked_and_copied_beside_it(inputs, monkeypatch):
    tarballs = {
        "monaco-editor": fake_tarball({"min/vs/loader.js": b"m", "esm/big.js": b"not needed"}),
        "pdfjs-dist": fake_tarball({"build/pdf.min.js": b"p", "build/pdf.worker.min.js": b"w"}),
    }
    fetched = []

    def fetch(url):
        fetched.append(url)
        return next(body for name, body in tarballs.items() if f"/{name}-" in url)

    monkeypatch.setattr(page, "_fetch", fetch)
    monkeypatch.setattr(page, "_unfetched", set())
    monkeypatch.setattr(
        page,
        "LIBS",
        {
            k: (pkg, v, hashlib.sha256(tarballs[pkg]).hexdigest(), keep, linked)
            for k, (pkg, v, _, keep, linked) in page.LIBS.items()
        },
    )
    run(inputs)
    add_run(inputs)
    page.write(inputs["run"])
    assert page_data(inputs)["libs"] == {
        "monaco": "lib/monaco-editor-0.52.2/min/vs",
        "pdfjs": "lib/pdfjs-dist-3.11.174/build",
    }
    lib = os.path.join(workspace(inputs), "lib")
    with open(os.path.join(lib, "monaco-editor-0.52.2", "min", "vs", "loader.js")) as f:
        assert f.read() == "m"
    assert sorted(os.listdir(os.path.join(lib, "pdfjs-dist-3.11.174", "build"))) == [
        "pdf.min.js",
        "pdf.worker.min.js",
    ]
    assert not os.path.exists(os.path.join(lib, "monaco-editor-0.52.2", "esm"))
    with open(os.path.join(workspace(inputs), "index.html")) as f:
        assert "cdnjs" not in f.read()
    page.write(inputs["run"])
    assert len(fetched) == 2  # from the cache
    monkeypatch.setattr(page, "CACHE", os.path.join(workspace(inputs), "empty-cache"))
    tarballs["pdfjs-dist"] = fake_tarball({"build/pdf.min.js": b"tampered"})
    shutil.rmtree(lib)
    page.write(inputs["run"])
    assert page_data(inputs)["libs"]["pdfjs"] == page.CDN["pdfjs"]


# ------------------------------------------------------------------ the pieces
def test_an_ocr_table_becomes_markdown_with_spans_given_once():
    html = "<table><tr><th colspan='2'>Age</th></tr><tr><td>0-4</td><td>5 | 9</td></tr></table>"
    assert ocr.table_md(html) == "| Age |  |\n|---|---|\n| 0-4 | 5 \\| 9 |"


def test_inputs_are_told_apart_by_what_they_are(inputs, tmp_path):
    """One directory holding the PDF, its OCR record and the project is enough: the PDF and the record go to
    withheld/, everything else into source/ as it is, under the directory's own name."""
    src = os.path.dirname(inputs["pdf"])
    found = sort_inputs([src])
    assert [os.path.basename(p) for p in found["documents"]] == ["report.pdf"]
    assert [os.path.basename(p) for p in found["ocr"]] == ["report.json.gz"]
    assert sorted(found["source"].values()) == [
        "src/kano_project/data/kano.db",
        "src/kano_project/scripts/loader.py",
    ]
    assert found["data"] == ["src/kano_project/data/kano.db"]
    (tmp_path / "notes.docx").write_text("x")  # delivered with the data: into source/, at the top
    assert list(sort_inputs([str(tmp_path / "notes.docx")])["source"].values()) == ["notes.docx"]
    with pytest.raises(SystemExit, match="no such input"):
        sort_inputs([str(tmp_path / "missing.pdf")])
    other = tmp_path / "x" / "kano_project"
    (other / "data").mkdir(parents=True)
    (other / "data" / "kano.db").write_text("")
    with pytest.raises(SystemExit, match="two inputs would be source/kano_project/data/kano.db"):
        sort_inputs([inputs["project"], str(other)])


# ------------------------------------------------------------------ the command
def capture_run(monkeypatch):
    seen = []

    def capture(args):
        with open(args.dataset_metadata) as f:
            seen.append((args, json.load(f), sorted(os.listdir(args.work_dir))))

    monkeypatch.setattr(engine, "run_and_report", capture)
    return seen


def test_a_run_on_a_built_dataset_is_given_its_context_source_and_lib(inputs, monkeypatch):
    """--datalib_dir naming a built dataset, no --input: the run is given the dataset's context/, source/ and
    lib/, and records which dataset it used."""
    assert run(inputs).exit_code == 0
    seen = capture_run(monkeypatch)
    monkeypatch.setattr(Team, "call", lambda *a: pytest.fail("a model was called"))
    result = cli(
        *("--datalib_dir", inputs["out"], "--out_dir", inputs["run"]),
        *("--intent", "Who carries parasites?", "--n_experiments", "1", "--model", MODEL),
    )
    assert result.exit_code == 0, result.output
    ((args, metadata, work_files),) = seen
    assert [os.path.basename(d) for d in args.datalib_dir] == ["context", "source"]
    assert (
        metadata["description"] == description(inputs)
        and metadata["intent"] == "Who carries parasites?"
        and metadata["name"] == "kano"
    )
    assert [d["name"] for d in metadata["datasets"]] == ["kano.db"]
    assert work_files == ["kano.db", "metadata.json"]
    assert args.out_dir == inputs["run"] and args.n_experiments == 1
    record = json.loads(Path(inputs["run"], ".context", "dataset.json").read_text())
    assert record == {
        "name": "kano",
        "path": "data/kano",
        "hash": context_pkg.content_hash(inputs["out"]),
    }


def test_the_same_command_without_context_only_builds_then_runs(inputs, monkeypatch):
    seen = capture_run(monkeypatch)
    result = cli(
        *given(inputs),
        *("--out_dir", inputs["run"], "--intent", "Q", "--n_experiments", "1", "--model", MODEL),
    )
    assert result.exit_code == 0, result.output
    ((args, metadata, _),) = seen
    assert metadata["description"] == description(inputs)
    assert os.path.isfile(os.path.join(inputs["run"], ".context", "dataset.json"))


def test_a_plain_data_library_keeps_its_meaning(tmp_path, monkeypatch):
    """A --datalib_dir that is no built dataset, with no --input, is a plain read-only data library."""
    lib = tmp_path / "refs"
    lib.mkdir()
    (lib / "README.md").write_text("Lookup tables.")
    data = tmp_path / "d.csv"
    data.write_text("a,b\n1,2\n")
    seen = capture_run(monkeypatch)
    out = str(tmp_path / "out")
    result = cli(
        *("--datalib_dir", str(lib), "--out_dir", out, "--n_experiments", "1", "--model", MODEL),
        str(data),
    )
    assert result.exit_code == 0, result.output
    ((args, metadata, _),) = seen
    assert args.datalib_dir == [str(lib)]
    assert [d["name"] for d in metadata["datasets"]] == ["d.csv"]
    assert not os.path.exists(os.path.join(out, ".context", "dataset.json"))


@pytest.mark.parametrize(
    "argv, message",
    [
        (["--context_only", "d.db"], "--context_only needs --input, or a built dataset"),
        (
            [*("--input", "x.pdf", "--datalib_dir", "ws/data/x"), "--dataset_metadata", "m.json"],
            "give no --dataset_metadata",
        ),
        (  # input mode: data come only through --input
            ["--input", "x.pdf", "--datalib_dir", "ws/data/x", "--n_experiments", "1", "d.db"],
            "the data come only through --input: give no dataset paths (d.db)",
        ),
        (["--input", "x.pdf", "--n_experiments", "1"], "as the one --datalib_dir"),
        (
            [*("--input", "x.pdf", "--datalib_dir", "a", "--datalib_dir", "b")],
            "as the one --datalib_dir",
        ),
        (["d.db"], "required: --n_experiments"),
        (["--n_experiments", "1"], "give dataset paths, --input or --dataset_metadata"),
    ],
)
def test_flags_that_do_not_go_together_are_errors(tmp_path, capsys, argv, message):
    with pytest.raises(SystemExit) as done:
        easy.cli_main(["--model", MODEL, "--out_dir", str(tmp_path / "out"), *argv])
    assert done.value.code == 2 and message in capsys.readouterr().err
    assert not (tmp_path / "out").exists()
