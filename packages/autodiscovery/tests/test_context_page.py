"""The page: WORKSPACE/index.html over a workspace (data/<name>/ and runs/<slug>/) in the format the build writes
(evidence.json, results.json, papers.json), and an older run's own OUT/index.html. Each test writes the page for a
small directory made by hand. No test calls a model."""

import gzip
import json
import os
import re
import shutil
import time

import pytest
from autodiscovery.context import page

KEPT = "Villages were visited every ten weeks."
CUT = "Prevalence was 42% in the wet season."
LAST = "A thick blood film was read for 200 fields."
PAGES = [  # (label, text) blocks of each page of the document's OCR record
    [("header", "Running head"), ("paragraph_title", "METHODS"), ("text", f"{KEPT}\n{CUT} {LAST}")],
    [("text", "Ages were estimated and may be wrong."), ("number", "2")],
]
BOX = [0.1, 0.2, 0.9, 0.3]
MARK = "[removed: result statement]"


def write(path, body):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(body)


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    def no_network(url):
        raise OSError("offline")

    monkeypatch.setattr(page, "CACHE", str(tmp_path / "cache"))
    monkeypatch.setattr(page, "_fetch", no_network)
    monkeypatch.setattr(page, "_unfetched", set())


@pytest.fixture
def out(tmp_path):
    out = tmp_path / "out"
    snippet = {
        "data": [
            {
                "snippet": {"text": f"{KEPT} {MARK} {LAST}", "section": "METHODS"},
                "id": "E1",
                "topic": "sampling_design",
                "page": 1,
            },
            {
                "snippet": {"text": "Ages were estimated and may be wrong."},
                "id": "E2",
                "topic": "limitations",
                "page": 2,
            },
        ]
    }
    write(out / "data" / "context" / "snippets" / "sampling.json", json.dumps(snippet, indent=1))
    write(
        out / "data" / "context" / "metadata.json",
        json.dumps(
            {
                "name": "kano",
                "datasets": [{"name": "../source/kano.db", "description": ""}],
            }
        ),
    )
    write(
        out / "data" / "context" / "context.md",
        "# Kano\n\n## Where the data come from\n\nVillages were visited. [snippets/sampling.json#E1] "
        "The table has 60 rows. [snippets/sampling.json#E2]\n\n## Cautions\n\nAges were estimated. [E2]\n",
    )
    start = len(KEPT) + 1
    left_out = {
        "data": [
            {
                "snippet": {"text": CUT, "snippetKind": "body"},
                "id": "R1",
                "topic": "sampling_design",
                "page": 1,
                "from": "E1",
                "marker": 0,
                "blockOffset": {"start": start, "end": start + len(CUT)},
                "why": "states a result",
                "stage": "audit round 2",
            }
        ],
        "retrievalVersion": "test",
    }
    write(out / "data" / "withheld" / "results.json", json.dumps(left_out, indent=1))
    (out / "data" / "withheld" / "report.pdf").write_bytes(b"%PDF-1.4 not a real one")
    record = {
        "pages": [
            {
                "res": {
                    "width": 1000,
                    "height": 1000,
                    "parsing_res_list": [
                        {
                            "block_id": k,
                            "block_label": label,
                            "block_content": text,
                            "block_bbox": [100, 200, 900, 300],
                        }
                        for k, (label, text) in enumerate(blocks)
                    ],
                }
            }
            for blocks in PAGES
        ]
    }
    with gzip.open(out / "data" / "withheld" / "abc.json.gz", "wt") as f:
        json.dump(record, f)
    state = {
        "documents": {"report.pdf": {"sha1": "abc", "ocr": "abc.json.gz"}},
        "snippets": {
            "E1": {"doc": "report.pdf", "page": 1, "k": 2, "label": "text", "box": BOX},
            "E2": {"doc": "report.pdf", "page": 2, "k": 0, "label": "text", "box": BOX},
        },
        "removed": [
            {
                "id": "R1",
                "snippet": "E1",
                "text": CUT,
                "why": "states a result",
                "stage": "audit round 2",
            }
        ],
    }
    write(out / ".context" / "build.json", json.dumps(state))
    return str(out)


def text(*path):
    with open(os.path.join(*path)) as f:
        return f.read()


def page_data(out):
    html = text(out, "index.html")
    raw = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S).group(
        1
    )
    return json.loads(raw.replace("<\\/", "</"))


def legacy_reader(out):
    return page_data(out)["datasets"][page.dataset_of(out)[0]]["reader"]


# ------------------------------------------------------------------ an older run, with a page of its own
def test_the_reader_is_given_each_snippet_where_it_is_on_its_page_and_in_its_text(out):
    page.write(out)
    card = legacy_reader(out)
    assert card["sources"] == {
        "report.pdf": {"label": "report.pdf", "kind": "document", "pdf": "report.pdf"}
    }
    # each page's text as the OCR read it, page furniture left out
    assert card["units"] == {
        "report.pdf#1": f"METHODS\n\n{KEPT}\n{CUT} {LAST}",
        "report.pdf#2": "Ages were estimated and may be wrong.",
    }
    assert card["unit_pages"] == {"report.pdf#1": 1, "report.pdf#2": 2}
    e1 = card["cites"]["E1"]
    assert {k: e1[k] for k in ("source", "page", "at", "unit", "boxes", "topic", "section")} == {
        "source": "report.pdf",
        "page": 1,
        "at": "page 1",
        "unit": "report.pdf#1",
        "boxes": [
            BOX
        ],  # its OCR block: its lines are found in the PDF's text layer as the page is drawn
        "topic": "sampling_design",
        "section": "METHODS",
    }
    flat = re.sub(r"\s+", " ", card["units"]["report.pdf#1"])
    a, z = e1["span"]  # around the removed sentence, from the first piece to the last
    assert flat[a:z] == f"{KEPT} {CUT} {LAST}"
    assert not [c for c in card["cites"] if c.startswith("P")]


def test_the_reader_is_given_the_removed_sentences_in_order_and_what_the_context_cites(out):
    page.write(out)
    card = legacy_reader(out)
    assert card["results"] == [
        {
            "id": "R1",
            "text": CUT,
            "why": "states a result",
            "stage": "audit round 2",
            "by": "audit",
            "round": 2,
            "where": "literature",
            "file": "data/out/withheld/results.json",
            "excerpt": "E1",
            "source": "report.pdf",
            "page": 1,
            "boxes": [BOX],
        }
    ]
    cards = page_data(out)["datasets"]["out"]["cards"]
    assert (cards["R1"]["kind"], cards["R1"]["file"]) == (
        "removed",
        "data/out/withheld/results.json",
    )
    assert card["context"] == [
        {
            "h": "Where the data come from",
            "s": [
                {"t": "Villages were visited. [snippets/sampling.json#E1]", "c": ["E1"]},
                {
                    "t": "The table has 60 rows. [snippets/sampling.json#E2]",
                    "c": ["E2"],
                },
            ],
        },
        {"h": "Cautions", "s": [{"t": "Ages were estimated. [E2]", "c": ["E2"]}]},
    ]


def test_without_the_build_state_a_removed_sentence_is_read_from_results_json(out):
    os.remove(os.path.join(out, ".context", "build.json"))
    page.write(out)
    reader = legacy_reader(out)
    assert reader["results"] == [
        {
            "id": "R1",
            "text": CUT,
            "why": "states a result",
            "stage": "audit round 2",
            "by": "audit",
            "round": 2,
            "where": "literature",
            "file": "data/out/withheld/results.json",
            "excerpt": "E1",
        }
    ]
    assert reader["units"] == {} and "span" not in reader["cites"]["E1"]


def test_the_page_carries_the_prototypes_reader_and_no_script_of_its_own_to_fetch(out):
    page.write(out)
    reader = page_data(out)["reader"]
    here = os.path.join(os.path.dirname(page.__file__), "reader")
    js = [text(here, f) for f in page.READER_JS]
    assert reader["js"] == js and "window.DATACARD_PLACE" in js[0]
    assert reader["css"] == text(here, "card.css")
    assert (
        'id="vbody"' in reader["body"]
        and 'id="pop"' in reader["body"]
        and "<script" not in reader["body"]
    )
    html = text(out, "index.html")
    assert (
        "<script src" not in html
    )  # the reader's libraries are linked from the frame the page writes


def test_a_context_without_a_pdf_has_no_reader(out):
    os.remove(os.path.join(out, "data", "withheld", "report.pdf"))
    page.write(out)
    assert "reader" not in page_data(out)


def test_the_graph_is_the_viewers_embed_mode_and_the_page_adds_no_bridge():
    """What the page needs of the viewer (its run panel behind a toggle, its panel sized, the chosen experiment said
    and taken) is the viewer's own embed mode, in its source; the page only asks for it."""
    assert not hasattr(page, "BRIDGE")
    js = text(os.path.dirname(page.__file__), "page.js")
    assert 'fr.src = f.src + "?embed=1"' in js
    assert '"autodiscovery:select"' in js and '"autodiscovery:node"' in js
    ui = os.path.join(os.path.dirname(page.__file__), *[".."] * 5, "ui", "src")
    if os.path.isdir(ui):  # a source checkout: the viewer's side of it
        view = text(ui, "app", "runs", "components", "RunView.tsx")
        assert "'autodiscovery:node'" in view and "'autodiscovery:select'" in view
        assert "new URLSearchParams(window.location.search).has('embed')" in text(
            ui, "report", "ReportPage.tsx"
        )


def test_a_snippets_section_is_read_from_the_build_state_before_its_file(out):
    path = os.path.join(out, ".context", "build.json")
    state = json.loads(text(path))
    state["snippets"]["E2"]["section"] = "CAUTIONS"
    write(path, json.dumps(state))
    page.write(out)
    data = page_data(out)
    assert data["datasets"]["out"]["cards"]["E2"]["section"] == "CAUTIONS"  # from the build
    assert (
        data["datasets"]["out"]["cards"]["E1"]["section"] == "METHODS"
    )  # an older build: from the snippet file
    assert data["datasets"]["out"]["reader"]["cites"]["E2"]["section"] == "CAUTIONS"


def test_the_reader_names_a_document_by_its_printed_title_where_the_build_read_one(out):
    path = os.path.join(out, ".context", "build.json")
    state = json.loads(text(path))
    state["dataset"] = {"name": "kano", "titles": {"report.pdf": "The Kano Study"}}
    write(path, json.dumps(state))
    page.write(out)
    assert legacy_reader(out)["sources"]["report.pdf"]["label"] == "The Kano Study"


def test_no_text_in_the_data_can_end_its_script_and_cardview_is_embedded_once(out):
    write(os.path.join(out, "data", "context", "lib", "notes.md"), "<!-- <script> </script> -->")
    page.write(out)
    html = text(out, "index.html")
    raw = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S)[1]
    assert "<" not in raw
    lib = next(f for f in json.loads(raw)["files"] if f["path"].endswith("/lib/notes.md"))
    assert lib["text"] == "<!-- <script> </script> -->"
    cardview = text(os.path.dirname(page.__file__), "reader", "cardview.js")
    assert html.count(cardview) == 1 and '<script id="cardview">' in html


def test_a_runs_index_that_cannot_be_written_is_a_warning(out, capsys):
    parent = os.path.dirname(out)
    os.chmod(parent, 0o555)
    try:
        assert page.write(out) == os.path.join(out, "index.html")
    finally:
        os.chmod(parent, 0o755)
    assert "runs index" in capsys.readouterr().err
    assert not os.path.exists(os.path.join(parent, "index.html"))


def test_a_library_that_could_not_be_fetched_is_not_fetched_again(out, monkeypatch):
    calls = []

    def no_network(url):
        calls.append(url)
        raise OSError("offline")

    monkeypatch.setattr(page, "_fetch", no_network)
    page.write(out)
    page.write(out)
    assert len(calls) == len(page.LIBS)
    assert page_data(out)["libs"] == page.CDN


def test_a_library_another_process_cached_first_is_used(tmp_path, monkeypatch):
    import hashlib
    import io
    import tarfile

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo("package/build/pdf.min.js")
        info.size = 2
        tar.addfile(info, io.BytesIO(b"//"))
    body = buf.getvalue()
    dest = os.path.join(page.CACHE, "pdfjs-dist-1")

    def raced(url):  # the other process finishes while this one downloads
        write(os.path.join(dest, "build", "pdf.min.js"), "//")
        return body

    monkeypatch.setattr(page, "_fetch", raced)
    sha = hashlib.sha256(body).hexdigest()
    assert page._cached("pdfjs-dist", "1", sha, ("build/",)) == dest
    assert sorted(os.listdir(page.CACHE)) == ["pdfjs-dist-1"]  # no partial left behind


def test_the_report_writes_the_page_when_a_run_starts_and_ends_and_at_most_a_minute_apart(
    out, monkeypatch
):
    from autodiscovery import report

    written = []
    monkeypatch.setattr(page, "write", lambda o: written.append(o))
    monkeypatch.setattr(report, "_page_written", {})
    report.generate_report(out, "RUNNING")  # the run starts
    report.generate_report(out, "RUNNING")  # an experiment, seconds later
    assert len(written) == 1
    monkeypatch.setattr(report, "_PAGE_EVERY_S", 0)
    report.generate_report(out, "RUNNING")  # an experiment, a minute later
    monkeypatch.setattr(report, "_PAGE_EVERY_S", 60)
    report.generate_report(out, "SUCCEEDED")  # the run ends
    assert len(written) == 3


def test_a_page_refused_for_a_changed_context_leaves_the_report(out, capsys):
    from autodiscovery import report

    write(os.path.join(out, "report", "data.js"), "window.AUTODISCOVERY_REPORT = {};")
    page.write(out)  # records what the run was given
    write(os.path.join(out, "data", "context", "context.md"), "changed")
    path = report.generate_report(out, "SUCCEEDED")
    assert path == os.path.join(out, "report", "index.html") and os.path.exists(path)
    assert "has changed since its run was given it" in capsys.readouterr().err


def test_the_viewers_copy_carries_the_bridge_and_the_citation_links(out):
    write(os.path.join(out, "report", "data.js"), "window.AUTODISCOVERY_REPORT = {};")
    write(
        os.path.join(out, "report", "index.html"), "<html><body><div id=root></div></body></html>"
    )
    page.write(out)
    graph = text(out, "report", "graph.html")
    links = text(os.path.dirname(page.__file__), "links.js")
    assert links in graph and graph.index(links) < graph.rindex("</body>")
    assert graph.count("<script>") == 1  # the viewer as it is, and that one script


FACE = "@font-face{font-family:Manrope;font-weight:%d;src:url(data:font/woff2;base64,AAAA)}"


def test_the_page_carries_the_viewers_fonts_and_fetches_none(out):
    viewer = "<style>@font-face{font-family:Lato;src:url(data:x)}" + FACE % 400 + FACE % 700
    write(os.path.join(out, "report", "index.html"), viewer + "</style>")
    assert page.fonts(out) == '<style id="fonts">' + FACE % 400 + FACE % 700 + "</style>"
    page.write(out)
    html = text(out, "index.html")
    assert page.fonts(out) in html and "fonts.googleapis.com" not in html and "{{" not in html


def test_without_a_built_viewer_the_font_is_linked(out, monkeypatch):
    monkeypatch.setattr(
        page, "VIEWER", os.path.join(out, "no-viewer.html")
    )  # a checkout that has not built it
    assert page.fonts(out) == page.FONT_LINK


def test_the_page_lists_the_folders_runs_and_carries_the_apps_logo_and_no_header(out):
    other = os.path.join(os.path.dirname(out), "other")
    write(os.path.join(other, ".context", "build.json"), "{}")
    write(os.path.join(os.path.dirname(out), "not-a-run", "notes.txt"), "")
    page.write(out)
    data, html = page_data(out), text(out, "index.html")
    assert data["home"] == "out" and [r["slug"] for r in data["runs"]] == ["other", "out"]
    assert data["runs"][
        0
    ] == {  # another run beside it: a page of its own, its folder lists what it has
        "slug": "other",
        "name": "",
        "status": "No run",
        "experiments": 0,
        "has": [],  # no stale data folder: each page's data is its own data/
        "href": True,
    }
    assert data["runs"][1] == {
        "slug": "out",
        "name": "",
        "status": "No run",
        "experiments": 0,
        "dataset": "out",
        "uses": {},
        "has": [],
    }
    assert data["files"][0] == {"path": "runs", "kind": "runs"}
    logo = text(os.path.dirname(page.__file__), "logo.svg").strip()
    assert 'aria-label="Asta AutoDiscovery"' in logo
    assert f'<a id="logo" href="#/runs">{logo}</a>' in html
    assert 'id="title"' not in html and 'id="status"' not in html and "All runs" not in html


def test_the_folders_index_is_not_written_over_someone_elses(out):
    write(os.path.join(os.path.dirname(out), "index.html"), "<html>mine</html>")
    page.write(out)
    assert text(os.path.dirname(out), "index.html") == "<html>mine</html>"
    assert [r["slug"] for r in page_data(out)["runs"]] == [
        "out"
    ]  # the page lists its runs all the same


def test_the_tree_is_the_same_for_a_run_that_keeps_what_it_was_given_under_data(out, tmp_path):
    new = {f["path"]: f["kind"] for f in page.files_of(out)}
    assert "data/out/context/context.md" in new and "data/out/withheld/report.pdf" in new
    first = (
        tmp_path / "first" / "out"
    )  # the first layout: OUT/context (source/ in it) and OUT/withheld
    for d in ("context", "withheld"):
        shutil.copytree(os.path.join(out, "data", d), first / d)
    shutil.copytree(os.path.join(out, ".context"), first / ".context")
    assert {f["path"]: f["kind"] for f in page.files_of(str(first))} == new
    assert page.cards_of(str(first)) == page.cards_of(out)


def test_withheld_snippets_have_cards_and_an_ocr_record_is_not_on_the_page(out):
    held = {"snippet": {"text": "Prevalence fell."}, "id": "E9", "topic": "sampling_design"}
    write(
        os.path.join(out, "data", "withheld", "snippets.json"),
        json.dumps({"data": [held | {"page": 1, "why": "It reports a result."}]}),
    )
    record = "abc.json.gz"
    card = page.cards_of(out)["E9"]
    assert (card["kind"], card["why"], card["file"]) == (
        "withheld",
        "It reports a result.",
        "data/out/withheld/snippets.json",
    )
    files = {f["path"].split("/")[-1]: f for f in page.files_of(out)}
    assert files["results.json"]["kind"] == "text" and "report.pdf" in files
    # an OCR record stays on disk for the build; the page has the PDF in its reader instead
    assert record not in files and os.path.isfile(os.path.join(out, "data", "withheld", record))
    assert "showOcr" not in text(os.path.dirname(page.__file__), "page.js")
    page.write(out)
    assert legacy_reader(out)["cites"]["E9"]["withheld"] is True


NODE = shutil.which("node")
CARDVIEW = """
global.window = {}; global.document = { querySelector: () => null };
eval(require("fs").readFileSync(process.argv[1], "utf8"));
const V = window.DatacardView, out = {};
for (const t of JSON.parse(process.argv[2])) out[t] = V.mathParts(t);
console.log(JSON.stringify({ math: out, blocks: V.blocks(process.argv[3]) }));
"""


@pytest.mark.skipif(not NODE, reason="needs Node.js to run cardview.js")
def test_a_table_snippet_is_a_table_and_ocr_math_is_text():
    import subprocess

    math = ["^{a}", r"\pm b", r"-20^{\circ}", r"\frac{1}{2}", "b_{1}", r"\hat{\mathrm{RD}} = b"]
    math += [r"P.\ falciparum", r"\unknown x", "observation^{a}"]
    table = (
        "Table 1 $ ^{a} $\n| Area |  | Rate $ \\pm b $ |\n|---|---|---|\n| A1 |  | 2\\n(3) |\nafter"
    )
    cardview = os.path.join(os.path.dirname(page.__file__), "reader", "cardview.js")
    got = json.loads(
        subprocess.run(
            [NODE, "-e", CARDVIEW, cardview, json.dumps(math), table],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    m = got["math"]
    assert m["^{a}"] == [["sup", "a"]] and m["b_{1}"] == [["", "b"], ["sub", "1"]]
    assert m[r"\pm b"] == [["", "± b"]] and m[r"-20^{\circ}"] == [["", "-20°"]]
    assert m[r"\frac{1}{2}"] == [["", "1/2"]] and m[r"P.\ falciparum"] == [["", "P. falciparum"]]
    assert m[r"\hat{\mathrm{RD}} = b"] == [["", "RD̂ = b"]]
    assert m[r"\unknown x"] == [["", "unknown x"]]  # not known: plain, no dollar or backslash
    assert m["observation^{a}"] == [["", "observation"], ["sup", "a"]]
    # prose, then the table without its empty column and its rule, then prose
    assert got["blocks"] == [
        "Table 1 $ ^{a} $",
        {"head": ["Area", "Rate $ \\pm b $"], "rows": [["A1", "2 (3)"]]},
        "after",
    ]


def test_a_link_names_its_citation_and_an_older_link_is_still_read():
    js = text(os.path.dirname(page.__file__), "page.js")
    assert (
        "q.cite || q.id" in js
        and "{ cite: id }" in js
        and "{ id: id }" not in js.replace("out.push({ id: id", "")
    )
    # and a link from before the runs/ tree goes where its file is now
    assert 'path === "graph" || path === hr' in js and "if (!files[path]) path = moved(path);" in js


def test_one_card_is_drawn_and_placed_by_cardview_everywhere():
    here = os.path.dirname(page.__file__)
    for f in ("page.js", "links.js", os.path.join("reader", "card-page.js")):
        js = text(here, f)
        assert "DatacardView.card(" in js and "DatacardView.place(" in js, f
    assert "registerHoverProvider" not in text(
        here, "page.js"
    )  # the editor's own hover is not used


def test_a_removed_sentence_is_given_to_its_snippets_card_and_never_to_the_context(out):
    """The page is for people: a snippet's card can show what its marks hide. Nothing of it is written to context/."""
    page.write(out)
    cards = page.cards_of(out)
    held = cards["E1"]["removed"]
    assert (
        [(h["id"], h["text"]) for h in held] == [("R1", CUT)]
        and held[0]["why"]
        and held[0]["stage"]
    )
    assert legacy_reader(out)["cites"]["E1"]["removed"][0]["text"] == CUT
    for r, _, fs in os.walk(os.path.join(out, "data", "context")):
        assert all(CUT not in text(r, f) for f in fs)
    # the layout to come: results.json lists each removed sentence, with the mark it replaced
    held = {"id": "R7", "snippet": "E1", "text": "A later one.", "why": "an estimate", "marker": 0}
    write(
        os.path.join(out, "data", "withheld", "results.json"),
        json.dumps({"data": [held | {"stage": "classifier pass 2"}]}),
    )
    first = page.cards_of(out)["E1"]["removed"][0]  # by the mark's index, before one with none
    assert first == {
        "id": "R7",
        "text": "A later one.",
        "why": "an estimate",
        "stage": "classifier pass 2",
    }


def test_every_snippet_is_marked_in_its_colour_and_what_is_withheld_does_not_take_them_over(out):
    """The reader underlines each snippet on its page: pink where an experiment cites it, green where the
    description does, grey otherwise; a withheld one is dashed. The page gives it what decides each."""
    page.write(out)
    data = page_data(out)
    cites = data["datasets"]["out"]["reader"]["cites"]
    assert all(
        cites[k].get("boxes") and cites[k]["page"] for k in ("E1", "E2")
    )  # each has its place
    cited = {
        c for sec in data["datasets"]["out"]["reader"]["context"] for s in sec["s"] for c in s["c"]
    }
    assert "E1" in cited  # green: the description cites it
    here = os.path.dirname(page.__file__)
    js, css = text(here, "reader", "card-page.js"), text(here, "reader", "card.css")
    assert (
        'cites[id] && cites[id].withheld ? " wh" : used(id) ? " used" : inContext(id) ? " ctx" : " idle"'
        in js
    )
    for rule in (  # an underline in each colour, never a fill
        ".pdf-only .bx.oth{background:transparent;box-shadow:inset 0 -1.5px 0 var(--v-green-60)}",
        ".pdf-only .bx.oth.idle{box-shadow:inset 0 -1.5px 0 var(--v-gray-50)}",
        ".pdf-only .bx.oth.used{background:transparent;box-shadow:inset 0 -2.5px 0 var(--v-pink-100)}",
    ):
        assert rule in css, rule
    # the dashed style is only for what is withheld or removed: no rule of it names a plain mark
    rules = [r.rsplit("{", 1) for r in re.sub(r"(?s)/\*.*?\*/", "", css).split("}") if "{" in r]
    dashed = [sel for sel, body in rules if "dashed" in body and ".bx" in sel]
    assert dashed and all(".wh" in one or ".rm" in one for sel in dashed for one in sel.split(","))
    # a quote is placed line by line even where the print differs a little, and an unplaced block is still marked
    page_js = text(here, "page.js")
    # pink: the page tells the reader which experiments' files cite what
    assert 'return r.path.indexOf(GRAPH + "/") === 0;' in page_js and "uses: uses" in page_js
    assert (
        '.replace(/[il|]/g, "1").replace(/o/g, "0")' in page_js
        and "spans.filter(Boolean)" in page_js
    )
    assert "m.boxes.length === 1 && b[3] - b[1] > 0.04" in js


def test_an_item_cited_more_than_once_opens_the_list_of_its_citations_in_scope():
    js = text(os.path.dirname(page.__file__), "page.js")
    assert 'if (search(id, "context")) return;' in js
    assert 'if (inExperiments(id).length > 1 && search(id, "experiments")) return;' in js
    assert (
        "if (list.length < 2) { scope = null; return false; }" in js
    )  # one citation: opened directly
    assert '"editor.action.referenceSearch.trigger"' in js  # the editor's own list, not a new one


def test_the_reader_and_a_markdown_file_share_one_switch():
    here = os.path.dirname(page.__file__)
    assert 'DatacardView.segment("View", "data-mode", [["pdf", "PDF"]' in text(
        here, "reader", "card-page.js"
    )
    js = text(here, "page.js")
    assert 'DatacardView.segment("View", "data-view", SWITCH[kind], view)' in js
    for pair in (  # a Markdown file; the description in metadata.json; the one snippets file
        '[["source", "Markdown"], ["preview", "Preview"]]',
        '[["context", "Context"], ["source", "JSON"]]',
        '[["source", "JSON"], ["topics", "By topic"]]',
    ):
        assert pair in js, pair
    assert (
        'VIEW = { md: "source", meta: "context", snippets: "source" }' in js
    )  # what each opens on
    assert 'id="md-view"' in text(here, "page.html") and 'id="preview"' not in text(
        here, "page.html"
    )


def test_a_run_with_one_snippets_file_and_no_context_md_reads_the_description_from_metadata(out):
    """The layout to come: context/snippets.json (each item with its topic) and no context.md; the description is
    metadata.json's, cited as [snippets.json#E1]."""
    ctx = os.path.join(out, "data", "context")
    items = []
    for f in sorted(os.listdir(os.path.join(ctx, "snippets"))):
        items += json.loads(text(ctx, "snippets", f))["data"]
    shutil.rmtree(os.path.join(ctx, "snippets"))
    write(os.path.join(ctx, "snippets.json"), json.dumps({"data": items}))
    desc = "# kano\n\n## How they were collected\n\nVisited every ten weeks. [snippets.json#E1]\n"
    meta = (
        json.loads(text(ctx, "metadata.json"))
        if os.path.exists(os.path.join(ctx, "metadata.json"))
        else {}
    )
    write(os.path.join(ctx, "metadata.json"), json.dumps(meta | {"description": desc}))
    if os.path.exists(os.path.join(ctx, "context.md")):
        os.remove(os.path.join(ctx, "context.md"))
    assert page.description_of(out) == desc
    cards = page.cards_of(out)
    assert cards["E1"]["file"] == "data/out/context/snippets.json" and cards["E1"]["topic"]
    page.write(out)
    data = page_data(out)
    paths = [f["path"] for f in data["files"]]
    assert "data/out/context/snippets.json" in paths and not any(
        p.endswith("context.md") for p in paths
    )
    assert data["datasets"]["out"]["reader"]["context"] == [
        {
            "h": "How they were collected",
            "s": [{"t": "Visited every ten weeks. [snippets.json#E1]", "c": ["E1"]}],
        }
    ]


def test_the_intent_is_the_runs_own_then_what_it_was_asked_and_never_an_empty_heading(out):
    report = {
        "run": {"name": "r", "status": "SUCCEEDED", "run_metadata": {"intent": ""}},
        "experiments": [],
    }
    write(
        os.path.join(out, "report", "data.js"),
        "window.AUTODISCOVERY_REPORT = " + json.dumps(report) + ";",
    )
    write(
        os.path.join(out, "args.json"),
        json.dumps({"user_query": "Who carries parasites?", "n_experiments": 3}),
    )
    page.write_experiments(out)
    assert text(out, "intent.md") == "# Intent\n\nWho carries parasites?\n"
    assert json.loads(text(out, "settings.json")) == {
        "n_experiments": 3
    }  # from args.json, the report having none
    write(os.path.join(out, "intent.md"), "The run's own words.\n")
    page.write_experiments(out)
    assert text(out, "intent.md") == "The run's own words.\n"  # its own file is kept
    os.remove(os.path.join(out, "intent.md"))
    write(os.path.join(out, "args.json"), "{}")
    page.write_experiments(out)
    assert text(out, "intent.md") == "# Intent\n\nNo intent recorded.\n"


def test_data_built_once_beside_the_runs_is_shown_under_its_name(tmp_path, out):
    """<root>/data/<name>/ beside <root>/runs/<slug>/: the run has no data of its own, and the page's tree is
    data/<name>/... for it too. A run that keeps its own is data/<its slug>/."""
    assert page.dataset_of(out) == ("out", None)
    root = tmp_path / "root"
    run, shared = root / "runs" / "r1", root / "data" / "kano"
    os.makedirs(run)
    for d in ("context", "withheld"):
        shutil.copytree(os.path.join(out, "data", d), shared / d)
    shutil.copytree(os.path.join(out, ".context"), run / ".context")
    assert page.dataset_of(str(run)) == ("kano", str(shared))
    paths = [f["path"] for f in page.files_of(str(run))]
    assert "data/kano/context/metadata.json" in paths and "data/kano/withheld/report.pdf" in paths
    assert not any(p.startswith("runs/r1/data") for p in paths)
    assert page.cards_of(str(run))["E1"]["file"].startswith("data/kano/context/")


def test_source_is_shown_as_it_was_delivered_with_tables_and_code(tmp_path, out):
    """data/<name>/source/ holds the delivered files in their own layout, data and code together (no lib/): a
    database's tables and a .csv are table previews, code is text; an older run's lib/ and data/ still open."""
    root = tmp_path / "root"
    run, shared = root / "runs" / "r1", root / "data" / "kano"
    os.makedirs(run)
    for d in ("context", "withheld"):
        shutil.copytree(os.path.join(out, "data", d), shared / d)
    shutil.copytree(os.path.join(out, ".context"), run / ".context")
    for d in ("data", "lib"):  # as the first layout had them: gone from context/
        shutil.rmtree(shared / "context" / d, ignore_errors=True)
    write(shared / "source" / "fitting" / "data" / "visits.csv", "village,n\n801,3\n802,5\n")
    write(shared / "source" / "fitting" / "scripts" / "load.py", "import csv\n")
    files = {f["path"]: f for f in page.files_of(str(run))}
    table = files["data/kano/source/fitting/data/visits.csv"]
    assert (table["kind"], table["columns"], table["rows"], table["count"]) == (
        "table",
        ["village", "n"],
        [["801", "3"], ["802", "5"]],
        2,
    )
    assert files["data/kano/source/fitting/scripts/load.py"]["lang"] == "python"
    assert not any("/lib/" in p for p in files)


# ------------------------------------------------------------------ a workspace, as the build writes it now
# WORKSPACE/data/kano/{context, source, withheld, .context} and two runs on it, runs/r1 and runs/r2. E1 is a passage
# with a result removed (R1); E2 a passage whole; E3 a passage withheld whole (R2, its only sentence, removed).
GONE = "Prevalence fell to 5% after spraying."
SUMMARY = (
    "# kano\n\n## Where the data come from\n\nVillages were visited every ten weeks. [E1] "
    "Ages were estimated. [E1, E2]\n\n## Known gaps and cautions\n\nAges may be wrong. [E2]\n"
)
ALL = (
    "\n## All snippets\n\n### Sampling\n\n"
    f"[E1] {KEPT} {MARK} {LAST}\n\n### Limitation\n\n[E2] Ages were estimated and may be wrong.\n"
)
PDF = b"%PDF-1.4 the kano report"


def record(uuid, text, page, topic, **more):
    return {
        "uuid": uuid,
        "text": text,
        "kind": "body",
        "topic": topic,
        "page": page,
        "section": "METHODS",
        **more,
    }


def store(paper, records):
    """A theorizer TheoryStore holding one ExtractionSchema and one ExtractionResult (one document)."""
    return {
        "extraction_schemas": {
            "extraction-schema-1": {
                "id": "extraction-schema-1",
                "schema": [
                    {"name": n, "type": "str", "description": ""}
                    for n in ("text", "kind", "topic", "page", "section")
                ],
            }
        },
        "extraction_results": {
            "extraction-result-1": {
                "id": "extraction-result-1",
                "paper_id": paper,
                "extraction_schema_id": "extraction-schema-1",
                "extracted_data": records,
            }
        },
    }


def add_report(run, experiments, name="kano run", status="SUCCEEDED"):
    report = {
        "run": {
            "name": name,
            "status": status,
            "run_metadata": {"intent": "Who carries parasites?"},
        },
        "experiments": [
            {"id_in_run": n, "hypothesis": "H", "analysis": analysis, "code": "", "code_output": ""}
            for n, analysis in enumerate(experiments, 1)
        ],
    }
    write(
        os.path.join(run, "report", "data.js"),
        "window.AUTODISCOVERY_REPORT = " + json.dumps(report) + ";",
    )
    write(
        os.path.join(run, "report", "index.html"), "<html><body><div id=root></div></body></html>"
    )


@pytest.fixture
def ws(tmp_path):
    import hashlib

    root = tmp_path / "ws"
    ds = root / "data" / "kano"
    sha1 = hashlib.sha1(PDF).hexdigest()
    write(
        ds / "context" / "metadata.json",
        json.dumps(
            {
                "name": "kano",
                "description": SUMMARY + ALL,
                "datasets": [
                    {"name": "../source/kano.csv", "description": "- P1: `kano.csv` has 2 rows."}
                ],
            }
        ),
    )
    write(ds / "context" / "README.md", "Cite as [E12].\n")
    masked = f"{KEPT} {MARK} {LAST}"
    write(
        ds / "context" / "evidence.json",
        json.dumps(
            store(
                sha1,
                [
                    record("E1", masked, 1, "sampling_design"),
                    record("E2", "Ages were estimated and may be wrong.", 2, "limitations"),
                ],
            ),
            indent=1,
        ),
    )
    start = len(KEPT) + 1
    write(
        ds / "withheld" / "evidence.json",
        json.dumps(
            store(
                sha1,
                [
                    record(
                        "E1",
                        f"{KEPT}\n{CUT} {LAST}",
                        1,
                        "sampling_design",
                        char_start=0,
                        char_end=90,
                        ocr_block="p1-b2",
                        boxes=["0.1 0.2 0.9 0.3"],
                    ),
                    record(
                        "E2",
                        "Ages were estimated and may be wrong.",
                        2,
                        "limitations",
                        ocr_block="p2-b0",
                        boxes=["0.1 0.2 0.9 0.3"],
                    ),
                    record(
                        "E3",
                        GONE,
                        2,
                        "sampling_design",
                        ocr_block="p2-b1",
                        boxes=["0.1 0.5 0.9 0.6"],
                    ),
                ],
            ),
            indent=1,
        ),
    )
    write(
        ds / "withheld" / "results.json",
        json.dumps(
            [
                {
                    "text": "It states the season's prevalence.",
                    "uuids": ["E1"],
                    "id": "R1",
                    "sentence": CUT,
                    "stage": "audit round 2",
                    "marker": 0,
                    "char_start": start,
                    "char_end": start + len(CUT),
                },
                {
                    "text": "It reports an effect.",
                    "uuids": ["E3"],
                    "id": "R2",
                    "sentence": GONE,
                    "stage": "classifier pass 1",
                    "marker": None,
                },
            ],
            indent=1,
        ),
    )
    write(
        ds / "withheld" / "papers.json",
        json.dumps(
            {
                "paperstore": {
                    sha1: {
                        "title": "The Kano Study",
                        "paper_markdown": "...",
                        "paper_urls": ["report.pdf"],
                    }
                }
            }
        ),
    )
    (ds / "withheld" / "report.pdf").write_bytes(PDF)
    pages = PAGES[:1] + [
        [("text", "Ages were estimated and may be wrong."), ("text", GONE), ("number", "2")]
    ]
    rec = {
        "sha1": sha1,
        "pages": [
            {
                "res": {
                    "width": 1000,
                    "height": 1000,
                    "parsing_res_list": [
                        {
                            "block_id": k,
                            "block_label": label,
                            "block_content": text,
                            "block_bbox": [100, 200, 900, 300],
                        }
                        for k, (label, text) in enumerate(blocks)
                    ],
                }
            }
            for blocks in pages
        ],
    }
    with gzip.open(ds / "withheld" / f"{sha1}.json.gz", "wt") as f:
        json.dump(rec, f)
    write(ds / "source" / "kano.csv", "village,n\n801,3\n802,5\n")
    write(
        ds / ".context" / "build.json",
        json.dumps({"cost": {"model": "openai/gpt-x", "usd": 1.25, "calls": 26}}),
    )
    for slug, cites in (("r1", "[E2]"), ("r2", "[E1]")):
        run = root / "runs" / slug
        add_report(str(run), [f"Ages are estimated {cites}, so bins are wide."])
        write(
            run / ".context" / "dataset.json",
            json.dumps({"name": "kano", "path": "data/kano", "hash": page.content_hash(str(ds))}),
        )
    return str(root)


def calls(path):
    """A data file of the workspace's page as {loader call: its argument}: one call a line."""
    out = {}
    with open(path) as f:
        for line in f:
            m = re.fullmatch(
                r"window\.AUTODISCOVERY_PAGE&&AUTODISCOVERY_PAGE\.(\w+)\((.*)\);", line.rstrip("\n")
            )
            assert m, line[:80]
            out[m[1]] = json.loads(m[2])
    return out


def ws_data(root):
    """What the workspace's page shows, put together as the shell does from its files: runs/index.js, each run's
    page.js and each dataset's page.js; the shell's own data (its code, no data) under "shell"."""
    index = calls(os.path.join(root, "runs", "index.js"))["index"]
    files, runs, datasets = [{"path": "runs", "kind": "runs"}], [], {}
    for entry in index["runs"]:
        page_js = os.path.join(root, "runs", entry["slug"], "page.js")
        runs.append(entry)
        if os.path.isfile(
            page_js
        ):  # (a run that has not written its own yet is listed, its files to come)
            got = calls(page_js)
            assert got["runIndex"] == entry
            files += got["run"]["files"]
    for name, light in index["datasets"].items():
        got = calls(os.path.join(root, "data", name, "page.js"))
        d = dict(got["dataset"])
        files += d.pop("files")
        d.pop("name")
        datasets[name] = d | {"run": light["run"]} if light["run"] else d
    shell = page_data(root)
    return {
        "workspace": True,
        "home": index["home"],
        "runs": runs,
        "datasets": datasets,
        "files": files,
        "index": index,
        "shell": shell,
        "libs": shell["libs"],
        "reader": shell.get("reader"),
    }


def test_a_workspace_has_one_page_holding_each_dataset_once_and_every_run(ws):
    run = os.path.join(ws, "runs", "r1")
    write(os.path.join(run, "index.html"), page.MADE_BY + " a page of the layout before")
    write(
        os.path.join(ws, "runs", "index.html"),
        page.MADE_BY + " the runs index of the layout before",
    )
    write(os.path.join(ws, "runs", "r2", "index.html"), "someone else's notes")
    page.write_workspace(ws)
    assert page.write(run) == os.path.join(ws, "index.html")
    data = ws_data(ws)
    paths = [f["path"] for f in data["files"]]
    assert data["workspace"] is True and data["home"] in ("r1", "r2")  # the latest run
    assert [r["slug"] for r in data["runs"]] == ["r1", "r2"] and all(
        r["dataset"] == "kano" for r in data["runs"]
    )
    assert paths.count("data/kano/withheld/report.pdf") == 1  # each PDF once
    for p in (
        "data/kano/context/metadata.json",
        "data/kano/context/evidence.json",
        "data/kano/withheld/evidence.json",
        "data/kano/withheld/results.json",
        "data/kano/withheld/papers.json",
        "data/kano/source/kano.csv",
        "runs/r1/experiments",
        "runs/r1/experiments/1/findings.md",
        "runs/r2/experiments",
        "runs/r2/experiments/1/findings.md",
        "runs/r1/intent.md",
    ):
        assert p in paths, p
    # no data in a run: data lives only under the top-level data/
    assert not any(re.match(r"runs/[^/]+/data", p) for p in paths)
    graph = next(f for f in data["files"] if f["path"] == "runs/r2/experiments")
    assert graph == {
        "path": "runs/r2/experiments",
        "kind": "frame",
        "src": "runs/r2/report/graph.html",
    }
    assert os.path.isfile(
        os.path.join(ws, "runs", "r2", "report", "graph.html")
    )  # every run's viewer copy
    # the per-run pages and the runs index of the layout before are gone; a file that is not ours stays
    assert not os.path.exists(os.path.join(run, "index.html"))
    assert not os.path.exists(os.path.join(ws, "runs", "index.html"))
    assert text(ws, "runs", "r2", "index.html") == "someone else's notes"
    assert data["libs"] == page.CDN and page.MADE_BY in text(ws, "index.html")
    # the shell holds the page's code and no data; each writer's data is a file of its own
    assert "files" not in data["shell"] and data["shell"]["workspace"] is True
    for f in ("runs/index.js", "runs/r1/page.js", "runs/r2/page.js", "data/kano/page.js"):
        assert os.path.isfile(os.path.join(ws, f)), f


def test_a_workspace_page_is_not_written_over_someone_elses(ws):
    write(os.path.join(ws, "index.html"), "<html>mine</html>")
    with pytest.raises(SystemExit, match="not a page auto-discovery wrote"):
        page.write(os.path.join(ws, "runs", "r1"))
    assert text(ws, "index.html") == "<html>mine</html>"


def test_cards_are_read_from_the_evidence_and_the_results(ws):
    page.write_workspace(ws)
    cards = ws_data(ws)["datasets"]["kano"]["cards"]
    assert cards["E1"] == {
        "kind": "snippet",
        "file": "data/kano/context/evidence.json",
        "text": f"{KEPT} {MARK} {LAST}",  # what the agents read, masked
        "topic": "sampling_design",
        "section": "METHODS",
        "page": 1,
        "pdf": "data/kano/withheld/report.pdf",
        "boxes": [[0.1, 0.2, 0.9, 0.3]],  # from withheld/evidence.json
        # what its mark shows when a person opens it: the sentence, the model's reason, the stage
        "removed": [
            {
                "id": "R1",
                "text": CUT,
                "why": "It states the season's prevalence.",
                "stage": "audit round 2",
            }
        ],
    }
    assert cards["R1"] == {
        "kind": "removed",
        "file": "data/kano/withheld/results.json",
        "text": CUT,
        "why": "It states the season's prevalence.",
        "stage": "audit round 2",
        "snippet": "E1",
        "marker": 0,
        "pdf": "data/kano/withheld/report.pdf",
        "page": 1,
        "boxes": [[0.1, 0.2, 0.9, 0.3]],
    }
    e3 = cards["E3"]  # nothing of it reached context/: withheld whole, and why
    assert (e3["kind"], e3["file"], e3["why"], e3["text"]) == (
        "withheld",
        "data/kano/withheld/evidence.json",
        "It reports an effect.",
        GONE,
    )
    assert (
        cards["R2"]["snippet"] == "E3" and cards["P1"]["file"] == "data/kano/context/metadata.json"
    )


def test_a_record_with_no_boxes_is_placed_by_its_ocr_block(ws):
    path = os.path.join(ws, "data", "kano", "withheld", "evidence.json")
    held = json.loads(text(path))
    for rec in held["extraction_results"]["extraction-result-1"]["extracted_data"]:
        rec.pop("boxes")
    write(path, json.dumps(held))
    page.write_workspace(ws)
    cards = ws_data(ws)["datasets"]["kano"]["cards"]
    assert cards["E1"]["boxes"] == [[0.1, 0.2, 0.9, 0.3]]  # block 2 of page 1, from the OCR record


def test_the_reader_is_given_each_passage_where_it_is_and_the_documents_text(ws):
    page.write_workspace(ws)
    data = ws_data(ws)
    card = data["datasets"]["kano"]["reader"]
    assert card["sources"] == {
        "report.pdf": {"label": "The Kano Study", "kind": "document", "pdf": "report.pdf"}
    }
    # each page's text as the OCR record (found by the PDF's SHA-1) reads it, page furniture left out
    assert card["units"]["report.pdf#1"] == f"METHODS\n\n{KEPT}\n{CUT} {LAST}"
    assert card["unit_pages"] == {"report.pdf#1": 1, "report.pdf#2": 2}
    e1 = card["cites"]["E1"]
    assert (e1["source"], e1["page"], e1["boxes"], e1["unit"]) == (
        "report.pdf",
        1,
        [[0.1, 0.2, 0.9, 0.3]],
        "report.pdf#1",
    )
    flat = re.sub(r"\s+", " ", card["units"]["report.pdf#1"])
    assert flat[e1["span"][0] : e1["span"][1]] == f"{KEPT} {CUT} {LAST}"
    assert (
        card["cites"]["E3"]["withheld"] is True
        and card["cites"]["E3"]["why"] == "It reports an effect."
    )
    r1, r2 = card["results"]
    assert (r1["id"], r1["text"], r1["why"], r1["stage"], r1["by"], r1["round"], r1["excerpt"]) == (
        "R1",
        CUT,
        "It states the season's prevalence.",
        "audit round 2",
        "audit",
        2,
        "E1",
    )
    assert (r2["id"], r2["by"], r2["round"], r2["page"]) == ("R2", "filter", 1, 2)
    # the reader code and its styles once, for every dataset's frame
    assert set(data["reader"]) == {"body", "css", "js"}


def test_each_colour_appears_and_pink_is_the_run_in_views(ws):
    """Green: the description's summary cites it (metadata.json). Pink: the run in view's experiments cite it. Grey:
    neither. The page gives each run what its experiments cite, and the dataset what its summary cites; the editor,
    the previews, the graph and the reader colour by them."""
    page.write_workspace(ws)
    data = ws_data(ws)
    ds = data["datasets"]["kano"]
    runs = {r["slug"]: r for r in data["runs"]}
    assert ds["cited"] == {"E1": 2, "E2": 2}  # green, from the summary in metadata.json
    assert runs["r1"]["uses"] == {"E2": [1]} and runs["r2"]["uses"] == {
        "E1": [1]
    }  # pink, each run its own

    def tone(i, run):
        return "pink" if i in runs[run]["uses"] else "green" if i in ds["cited"] else "grey"

    assert {tone("E2", "r1"), tone("E1", "r1"), tone("E3", "r1")} == {"pink", "green", "grey"}
    assert (tone("E1", "r2"), tone("E2", "r2")) == ("pink", "green")  # another run, other pinks
    # a link into the dataset is read with the latest run on it
    assert ds["run"] in runs
    js = text(os.path.dirname(page.__file__), "page.js")
    assert 'return !cards[id] ? "missing" : uses[id] ? "pink" : cited[id] ? "green" : "grey";' in js
    assert "uses = run && ds && RUNS[run].dataset === ds ? RUNS[run].uses || {} : {};" in js
    assert (
        'toPdf(ds, { type: "datacard:uses", uses: readerUses(ds), run:' in js
    )  # the reader told when the run changes
    reader = text(os.path.dirname(page.__file__), "reader", "card-page.js")
    assert "usesRun = d.run || null; if (card) { decorateUses(); repaint(); }" in reader


def test_the_all_snippets_section_is_rendered_but_not_counted(ws):
    """The description lists every passage after the writer's summary. "Cited by N" and green count the summary's
    sentences only; the list's lines are links all the same, and the reader's context is the summary."""
    desc = page.description_of(os.path.join(ws, "runs", "r1"))
    assert desc == SUMMARY + ALL and page.summary_of(desc).strip() == SUMMARY.strip()
    page.write_workspace(ws)
    ds = ws_data(ws)["datasets"]["kano"]
    assert (
        "E3" not in ds["cited"] and ds["cited"]["E1"] == 2
    )  # not 3: the list's own [E1] is not counted
    assert [s["h"] for s in ds["reader"]["context"]] == [
        "Where the data come from",
        "Known gaps and cautions",
    ]
    js = text(os.path.dirname(page.__file__), "page.js")
    assert (
        "function inContext(id) { return refsOf(id).filter(function (r) { return r.path === DESC && !r.listed; }); }"
        in js
    )
    assert (
        'nav = pane.appendChild(el("nav", { class: "jump", "aria-label": "Context" }))' in js
    )  # jumps between them
    assert (
        'sec = doc.appendChild(el("details", { open: "", id: "ctx-t" + i }))' in js
    )  # a topic closes
    assert "content-visibility: auto" in text(
        os.path.dirname(page.__file__), "page.css"
    )  # laid out where in view


def test_a_run_whose_dataset_changed_is_listed_not_shown(ws, capsys):
    write(os.path.join(ws, "data", "kano", "source", "kano.csv"), "village,n\n801,4\n")
    write(
        os.path.join(ws, "runs", "r2", ".context", "dataset.json"),
        json.dumps({"name": "kano", "hash": page.content_hash(os.path.join(ws, "data", "kano"))}),
    )
    page.write_workspace(ws)
    data = ws_data(ws)
    r1 = next(r for r in data["runs"] if r["slug"] == "r1")
    assert r1["changed"] is True and not any(
        f["path"].startswith("runs/r1/") for f in data["files"]
    )
    assert any(f["path"].startswith("runs/r2/") for f in data["files"])
    assert "has changed since the run r1 used it" in capsys.readouterr().err


def test_the_workspace_page_is_rewritten_as_experiments_finish_at_most_once_a_minute(
    ws, monkeypatch
):
    """AutoDS refreshes its report when a run starts and after each experiment (run.py's _update_report); the
    workspace's page goes with it, at most once a minute while the run goes on, and always when it ends."""
    from autodiscovery import report

    run = os.path.join(ws, "runs", "r1")
    written = []
    monkeypatch.setattr(page, "write", lambda o: written.append(o))
    monkeypatch.setattr(report, "_page_written", {})
    report.generate_report(run, "RUNNING")  # the run starts
    report.generate_report(run, "RUNNING")  # an experiment finishes, seconds later
    assert written == [run]
    monkeypatch.setattr(report, "_PAGE_EVERY_S", 0)
    report.generate_report(run, "RUNNING")  # an experiment finishes, a minute later
    monkeypatch.setattr(report, "_PAGE_EVERY_S", 60)
    report.generate_report(run, "RUNNING")  # and another, seconds after that
    assert len(written) == 2
    report.generate_report(run, "SUCCEEDED")  # the run ends
    assert len(written) == 3


def test_a_run_in_progress_shows_as_running_with_its_experiments_so_far(ws):
    """While a run goes on its report says RUNNING and lists the experiments finished so far: the page shows it
    running in `runs`, and those experiments in its graph and its folders."""
    run = os.path.join(ws, "runs", "r1")
    add_report(run, ["First [E2]."], status="RUNNING")
    page.write(run)
    data = ws_data(ws)
    r1 = next(r for r in data["runs"] if r["slug"] == "r1")
    assert (r1["status"], r1["experiments"]) == ("Running", 1)
    paths = [f["path"] for f in data["files"]]
    assert "runs/r1/experiments" in paths and "runs/r1/experiments/1/findings.md" in paths
    add_report(
        run, ["First [E2].", "Second [E1]."], status="RUNNING"
    )  # another experiment finishes
    page.write(run)
    data = ws_data(ws)
    assert next(r for r in data["runs"] if r["slug"] == "r1")["experiments"] == 2
    assert "runs/r1/experiments/2/findings.md" in [f["path"] for f in data["files"]]


def test_the_page_is_written_whole_then_put_in_place(ws, monkeypatch):
    page.write_workspace(ws)
    before = text(ws, "index.html")
    assert not partials(ws)  # nothing left beside it

    def refused(a, b):
        raise OSError("disk full")

    monkeypatch.setattr(page.os, "replace", refused)
    with pytest.raises(OSError):
        page.write_workspace(ws)
    assert text(ws, "index.html") == before  # the page a reader opens is never half written
    assert not partials(ws)


def test_a_card_names_the_run_whose_experiments_are_pink():
    """A link into a dataset is read with the latest run on it: the card's Experiments row names that run."""
    here = os.path.dirname(page.__file__)
    assert 'if (ctx.run) ex.appendChild(el("span", "dcv-plain dcv-run", ctx.run));' in text(
        here, "reader", "cardview.js"
    )
    assert "run: usesRun()" in text(here, "page.js")
    assert "uses: usesByExp, citedBy: counts, run: usesRun }" in text(
        here, "reader", "card-page.js"
    )
    assert "run: run, finding" in text(here, "links.js")


def test_what_the_models_cost_is_shown_quietly(ws):
    summary = {
        "calls": 4,
        "prompt_tokens": 1000,
        "cached_prompt_tokens": 400,
        "completion_tokens": 50,
        "usd": 0.5,
    }
    write(
        os.path.join(ws, "runs", "r1", "llm_usage_summary.json"),
        json.dumps({"totals": summary, "by_model": {"m": summary}}),
    )
    write(  # an older run: no cached tokens, no dollars
        os.path.join(ws, "runs", "r2", "llm_usage_summary.json"),
        json.dumps({"totals": {"calls": 2, "prompt_tokens": 10, "completion_tokens": 5}}),
    )
    page.write_workspace(ws)
    data = ws_data(ws)
    runs = {r["slug"]: r for r in data["runs"]}
    assert runs["r1"]["cost"] == [
        "Total",
        4,
        1000,
        400,
        50,
        0.5,
    ]  # the runs list: $0.50 · 40% cached
    assert runs["r2"]["cost"] == ["Total", 2, 10, None, 5, None]  # "—" on the page
    files = {f["path"]: f for f in data["files"]}
    # the breakdown is the run's own record in the editor; the dataset's, its build's record of cost
    usage = files["runs/r1/llm_usage_summary.json"]
    assert (usage["kind"], usage["lang"]) == ("text", "json")
    assert json.loads(usage["text"])["totals"]["usd"] == 0.5
    build = files["data/kano/usage.json"]
    assert json.loads(build["text"]) == {"model": "openai/gpt-x", "usd": 1.25, "calls": 26}
    js = text(os.path.dirname(page.__file__), "page.js")
    assert 'var DASH = "—";' in js and '" cached"' in js and "showUsage" not in js


def test_links_follow_the_route_and_older_links_still_land(ws):
    js = text(os.path.dirname(page.__file__), "page.js")
    # the run in view is the route's: #/runs/<slug>/..., or for #/data/<name>/... the run last in view if it used it
    assert "if (run) return setScope(run, RUNS[run].dataset || null);" in js
    assert (
        "if (ds) return setScope(cur.run && RUNS[cur.run].dataset === ds ? cur.run : DS[ds].run || null, ds);"
        in js
    )
    # older links: the first tree, a run's data/, and an older dataset's files, where they are now
    assert 'path === "graph" || path === hr' in js and "if (!files[path]) path = moved(path);" in js
    assert '"context/evidence.json"' in js and '"withheld/results.json"' in js
    assert "q.cite || q.id" in js
    # a citation's place in an evidence file: its "uuid"
    assert "/evidence\\.json$/.test(c.file) ? '\"uuid\": \"' + id + '\"'" in js


def test_reader_cards_sit_beside_their_mark_and_a_clicked_mark_is_the_open_one():
    here = os.path.dirname(page.__file__)
    reader = text(here, "reader", "card-page.js")
    # a click on any mark (a removed sentence too) moves the outline and its ID there, and flashes it
    assert "viewer.focus = mid;\n      followedId = mid; flashed = false;" in reader
    # the card is anchored to the mark: it scrolls with the page and closes once the mark leaves the view
    assert (
        '$("#vbody").addEventListener("scroll", anchorPop' in reader
        and "if (!r) return hidePop();" in reader
    )
    assert (
        "{ side: true, bounds:" in reader
    )  # beside the mark's lines, in the page's margin where there is room
    page_js = text(here, "page.js")
    assert (
        '$("pane").addEventListener("scroll", anchorCard' in page_js
        and "editor.onDidScrollChange(function () { anchorCard(); });" in page_js
    )


def test_the_cards_path_stays_on_one_line_with_a_native_tooltip():
    css_js = text(os.path.dirname(page.__file__), "reader", "cardview.js")
    rule = re.search(r'"\.dcv-path\{[^"]*"', css_js)[0]
    assert "white-space:nowrap" in rule and "text-overflow:ellipsis" in rule
    assert (
        ".dcv-path:hover,.dcv-path:focus-visible{color:#faf2e9;}" in css_js
    )  # hover changes nothing but colour
    assert 'pb.title = where + "#" + id;' in css_js


def test_a_removed_sentences_card_says_why_and_by_which_stage():
    js = text(os.path.dirname(page.__file__), "reader", "cardview.js")
    assert 'var why = rowOf("Why");' in js and '"Flagged by the " + f.stage' in js


def test_an_evidence_file_opens_with_json_and_by_topic(ws):
    js = text(os.path.dirname(page.__file__), "page.js")
    assert (
        'f.path === base + "evidence.json" || f.path === base + "snippets.json" ? "snippets"' in js
    )
    assert "if (raw.extraction_results) {" in js  # By topic groups the records by their topic slot


def test_every_runs_folders_are_in_the_tree_from_the_start(ws):
    """Every run's folders, another run's experiments among them, are files of the page: each has its caret before
    any click; no run lists a data folder."""
    page.write_workspace(ws)
    paths = [f["path"] for f in ws_data(ws)["files"]]
    for slug in ("r1", "r2"):
        assert any(p.startswith(f"runs/{slug}/experiments/1/") for p in paths)
    js = text(os.path.dirname(page.__file__), "page.js")
    assert '("data", True)' not in text(os.path.dirname(page.__file__), "page.py")
    assert "var folder = Object.keys(c.children).length > 0" in js


def partials(root):
    return [
        os.path.join(r, f)
        for r, _, fs in os.walk(root)
        for f in fs
        if f.startswith(".page.") or f.endswith(".part")
    ]


def mtimes(root, *paths):
    return {p: (os.stat(os.path.join(root, p)).st_mtime_ns, text(root, p)) for p in paths}


def test_a_runs_update_rewrites_only_its_own_file(ws):
    """Each writer owns its file: a run's update writes its own runs/<slug>/page.js and runs/index.js, and nothing of
    another run's, the dataset's (already written) or the shell (unchanged)."""
    page.write_workspace(ws)
    others = ("index.html", "runs/r2/page.js", "data/kano/page.js")
    before, mine = mtimes(ws, *others), text(ws, "runs", "r1", "page.js")
    time.sleep(0.01)
    add_report(os.path.join(ws, "runs", "r1"), ["First [E2].", "Second [E1]."], status="RUNNING")
    page.update_run(os.path.join(ws, "runs", "r1"))
    assert mtimes(ws, *others) == before
    assert text(ws, "runs", "r1", "page.js") != mine
    entry = next(r for r in ws_data(ws)["runs"] if r["slug"] == "r1")
    assert (entry["status"], entry["experiments"]) == ("Running", 2)


def test_the_shell_is_written_when_missing_or_its_code_changes(ws, monkeypatch):
    page.write_shell(ws)
    first = os.stat(os.path.join(ws, "index.html")).st_mtime_ns
    page.write_shell(ws)
    assert os.stat(os.path.join(ws, "index.html")).st_mtime_ns == first  # the same code: not again
    monkeypatch.setattr(page, "shell_version", lambda root: "another")
    page.write_shell(ws)
    assert 'content="another"' in text(ws, "index.html")


def test_a_datasets_page_is_written_when_built_and_not_again_while_unchanged(ws):
    ds = os.path.join(ws, "data", "kano")
    page.write_dataset(ds)
    path = os.path.join(ds, "page.js")
    first = os.stat(path).st_mtime_ns
    page.write_dataset(ds)
    page.update_run(os.path.join(ws, "runs", "r1"))  # a run never writes it while it is there
    assert os.stat(path).st_mtime_ns == first
    light = calls(path)["datasetIndex"]
    assert ["data/kano/withheld/report.pdf", "pdf"] in light["paths"] and "files" not in light


CONCURRENT = """
import sys, json, os
from autodiscovery.context import page
run = sys.argv[1]
for n in range(1, 6):
    report = {"run": {"name": "r", "status": "RUNNING"}, "experiments": [
        {"id_in_run": k, "hypothesis": "H", "analysis": "A [E1].", "code": "", "code_output": ""}
        for k in range(1, n + 1)]}
    with open(os.path.join(run, "report", "data.js"), "w") as f:
        f.write("window.AUTODISCOVERY_REPORT = " + json.dumps(report) + ";")
    page.update_run(run)
"""


def test_runs_writing_at_once_leave_a_valid_index_and_pages(ws):
    """Five runs on one workspace, each updating its page as its experiments finish, all at once: every file is
    whole, the index lists every run as it last wrote itself, and nothing is left half written."""
    import subprocess
    import sys

    page.write_workspace(ws)
    slugs = [f"p{i}" for i in range(5)]
    for slug in slugs:
        run = os.path.join(ws, "runs", slug)
        add_report(run, ["A [E1]."], status="RUNNING")
        write(
            os.path.join(run, ".context", "dataset.json"),
            text(ws, "runs", "r1", ".context", "dataset.json"),
        )
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    procs = [
        subprocess.Popen([sys.executable, "-c", CONCURRENT, os.path.join(ws, "runs", s)], env=env)
        for s in slugs
    ]
    assert all(p.wait(timeout=120) == 0 for p in procs)
    data = ws_data(ws)  # the index as the last writer left it
    runs = {r["slug"]: r for r in data["runs"]}
    assert set(slugs) <= set(runs)
    page.write_runs_index(ws)
    assert ws_data(ws)["index"] == data["index"]  # the last writer's is right: as a fresh scan
    for s in slugs:
        assert (runs[s]["status"], runs[s]["experiments"]) == ("Running", 5)
        assert f"runs/{s}/experiments/5/findings.md" in [f["path"] for f in data["files"]]
    assert not partials(ws)


def test_the_page_loads_its_files_as_scripts_so_it_opens_from_disk():
    """From file:// a page cannot fetch the files beside it, but it can load them as scripts: each data file is
    one call of the page's loader a line, and the page reads nothing any other way."""
    js = text(os.path.dirname(page.__file__), "page.js")
    assert 'var s = document.createElement("script");' in js
    assert "fetch(" not in js and "XMLHttpRequest" not in js
    assert 'loadData("runs/index.js", "index", true)' in js
    assert 'loadData("runs/" + encodeURIComponent(slug) + "/page.js", key, fresh)' in js
    assert 'loadData("data/" + encodeURIComponent(name) + "/page.js", key)' in js
    assert "setInterval(watch, 30000);" in js  # a run going on is read again every 30 seconds


def test_a_removed_sentences_mark_opens_its_own_card():
    here = os.path.dirname(page.__file__)
    cv = text(here, "reader", "cardview.js")
    assert 'button("dcv-rm", "removed: result statement", "data-dcv-held", held.id)' in cv
    assert 'b.setAttribute("aria-haspopup", "dialog");' in cv
    assert "dcv-held-text" not in cv  # no inline expansion
    js = text(here, "page.js")
    assert "function openHeld(btn)" in js and "if (hd) return openHeld(hd);" in js
    assert 'var hb = t.closest("[data-dcv-held]");' in text(here, "reader", "card-page.js")
    assert 'hd = t.closest("[data-dcv-held]")' in text(here, "links.js")


# ------------------------------------------------------------------ Python's colours
def monarch(grammar, source):
    """The page's Python grammar (python-tokens.json) run as Monaco's Monarch runs it, a line at a time: each
    line's tokens as (kind, text)."""
    states = {k: [(re.compile(r[0]), r[1]) for r in v] for k, v in grammar["tokenizer"].items()}
    stack, out = ["root"], []
    for line in source.split("\n"):
        toks, at = [], 0
        while at < len(line):
            for rx, action in states[stack[-1]]:
                m = rx.match(line, at)
                if not m or m.end() == at:
                    continue
                kind = action
                if isinstance(action, dict):
                    kind = action.get("token")
                    if "cases" in action:
                        key = "@keywords" if m[0] in grammar["keywords"] else "@default"
                        kind = action["cases"][key]
                    nxt = action.get("next")
                    if nxt == "@pop":
                        stack.pop()
                    elif nxt:
                        stack.append(nxt[1:])
                if kind != "white" and toks and toks[-1][0] == kind and toks[-1][2] == at:
                    toks[-1] = (
                        kind,
                        toks[-1][1] + m[0],
                        m.end(),
                    )  # (Monaco joins tokens of one kind)
                elif kind != "white":
                    toks.append((kind, m[0], m.end()))
                at = m.end()
                break
            else:
                raise AssertionError(f"no rule at {line[at:]!r} in {stack[-1]}")
        out.append([t[:2] for t in toks])
    return out


PY = r'''a = f'x {b[0]} y'
m = read(f"""SELECT * FROM t WHERE method={int(method[0])} AND n='{name}' """)
c = rf"\d {d['k']} {{literal}}"
e = b'bytes'
g = f"{h("q")}" + Rb"""raw"""
s = """doc
still {not} code"""
def after(x):  # back to normal
    return x + 1'''


def test_python_f_strings_are_coloured_and_what_follows_is_code_again():
    """Monaco's own Python grammar colours everything after a triple-quoted f-string with {...} as a string. The
    page's: prefixes on every quote, an f-string's {...} as code with nested quotes and brackets, doubled braces as
    escapes, and code again after it. (The same lines in ' quotes are the experiments' own code.py.)"""
    grammar = json.loads(text(os.path.dirname(page.__file__), "python-tokens.json"))
    for src in (PY, PY.replace('"""', "'''")):
        lines = monarch(grammar, src)
        assert ("identifier", "method") in lines[1] and ("number", "0") in lines[1]
        assert lines[1][-1] == ("delimiter.bracket", ")")  # the triple-quoted f-string closed
        assert ("string", "'k'") in lines[2]
        assert ("string.escape", "{{") in lines[2] and ("string.escape", "}}") in lines[2]
        assert lines[3] == [("identifier", "e"), ("delimiter", "="), ("string", "b'bytes'")]
        assert ("string", '"q"') in lines[4] and lines[4][-1][1].startswith("Rb")
        assert lines[6] == [("string", src.split("\n")[6])]  # a plain string's braces are its text
        assert lines[7][0] == ("keyword", "def") and lines[7][-1][0] == "comment"  # code again
        assert lines[8] == [
            ("keyword", "return"),
            ("identifier", "x"),
            ("delimiter", "+"),
            ("number", "1"),
        ]
    js = text(os.path.dirname(page.__file__), "page.js")
    assert 'f.lang === "python" && D.python ? "py" : f.lang' in js
