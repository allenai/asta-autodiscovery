"""The page over datasets built from documents and the runs on them, as one page of files.

A workspace (WORKSPACE/data/<name>/ beside WORKSPACE/runs/<slug>/) has one page, WORKSPACE/index.html: every
dataset under data/, each once (its PDFs carried once), and every run under runs/. It is written when a run
finishes (the run's report) and by `python -m autodiscovery.report OUT`. A run outside that layout (an older
one: OUT/context and OUT/withheld, or OUT/data/...) keeps a page of its own, OUT/index.html.

The page is one file that opens from disk. It holds the text of every file it shows and each PDF (a page opened
from disk cannot read the files beside it), with page.js and page.css inlined; it links figures and each run's
copy of AutoDiscovery's viewer (runs/<slug>/report/graph.html) where they are. Monaco and pdf.js are fetched once
from npm into a cache (~/.cache/autodiscovery/page-libs, each tarball checked against a pinned sha256) and copied
to lib/ beside the page, so the page needs no network; where they cannot be fetched it links cdnjs instead.

A dataset is read from what the build writes: context/metadata.json (its description, the context, cites
[E12]; after the writer's summary it may list every passage under "All snippets"), context/evidence.json (a
theorizer TheoryStore: one ExtractionResult per document, a record per passage with its `uuid` E12 and its text,
each result statement masked), withheld/evidence.json (the same records verbatim, with where each is on its
page), withheld/papers.json (each document), withheld/results.json (each removed sentence: the model's reason,
the record it came from, its stage and its mark), and the PDFs and their OCR records. An older build's
snippets.json, snippet file per topic, results.md and context.md are still read.

With a run (OUT/report/data.js, which AutoDiscovery writes), its experiments are first written as files:
intent.md, settings.json and experiments/<n>/{summary.md, findings.md, figure-*, plan.md, code.py, output.txt,
review.md}; the viewer's copy OUT/report/graph.html carries links.js, which makes the citations in it links;
the page frames it in the viewer's own embed mode (?embed=1). A run in a workspace records the dataset it used in
.context/dataset.json, with a hash of what it was given: a run whose dataset has changed since is listed, not
shown. An older run records no hash, so the first page written after it records the sha256 of each file of
OUT/context in OUT/.context/given.json and refuses to write the page again once the context differs.
"""

from __future__ import annotations

import base64
import hashlib
import html
import io
import json
import os
import re
import shutil
import sqlite3
import sys
import tarfile
import tempfile
import time
import urllib.request
from importlib import resources

LANG = {
    ".md": "markdown",
    ".json": "json",
    ".py": "python",
    ".r": "r",
    ".sql": "sql",
    ".txt": "plaintext",
    ".csv": "plaintext",
}
IMAGES = (".svg", ".png", ".jpg", ".jpeg")
DATABASES = (".db", ".sqlite", ".sqlite3")
PREVIEW_ROWS = 40
SETTINGS = (
    "domain",
    "n_experiments",
    "mcts_selection",
    "exploration_weight",
    "surprisal_width",
    "evidence_weight",
)
# The page's two libraries, from npm: package, version, sha256 of its tarball, the files kept, the folder linked.
LIBS = {
    "monaco": (
        "monaco-editor",
        "0.52.2",
        "c280cdcf0b0c13d1a2bf01af958d4387ed06d7f6c918401d00c4adcae1bc72b6",
        ("min/vs/",),
        "min/vs",
    ),
    "pdfjs": (
        "pdfjs-dist",
        "3.11.174",
        "11402926f38e7d5c71e63f4c3fdcfcb9172afd5bd202900994cecfa8ee7a98c4",
        ("build/pdf.min.js", "build/pdf.worker.min.js"),
        "build",
    ),
}
CDN = {
    "monaco": "https://cdnjs.cloudflare.com/ajax/libs/monaco-editor/0.52.2/min/vs",
    "pdfjs": "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174",
}
CACHE = os.path.join(
    os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "autodiscovery", "page-libs"
)
MADE_BY = '<meta name="generator" content="auto-discovery context">'
MARK = "[removed: result statement]"  # build.MARK; the page imports neither build nor check
# A citation, as page.js reads one: [E12], [E3, E25], an older [snippets/x.json#E12, metadata.json#P3].
REF = r"(?:[\w./-]+#)?([EPR]\d+)(?:\.md)?"
CITE_GROUP = re.compile(r"\[(" + REF + r"(?:\s*[,;]\s*" + REF + r")*)\]")
# The heading after the writer's summary under which the description lists every passage (page.js: ALL_SNIPPETS)
ALL_SNIPPETS = re.compile(r"(?mi)^#{1,6}[ \t]+All snippets[ \t]*$")
# in the frame, after its data and the page's own cardview.js (the frame takes that script's text from the page)
READER_JS = ("card-page.js",)


def read(path: str) -> str:
    with open(path, errors="replace") as f:
        return f.read()


def _json(path: str, default=None):
    """A JSON file, or `default` where there is none or it cannot be read."""
    if not os.path.isfile(path):
        return default
    try:
        return json.loads(read(path))
    except ValueError:
        return default


def pdf_bytes(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def _belief(p) -> str:
    if p is None:
        return "-"
    label = (
        "Likely true"
        if p >= 0.8
        else "Maybe true"
        if p >= 0.6
        else "Uncertain"
        if p > 0.4
        else "Maybe false"
        if p > 0.2
        else "Likely false"
    )
    return f"{label} ({p:.3f})"


def _plan(plan) -> str:
    if isinstance(plan, str):
        return plan
    if not isinstance(plan, dict):
        return json.dumps(plan, indent=2, ensure_ascii=False)
    out = []
    for k, v in plan.items():
        out.append(f"## {k.replace('_', ' ').capitalize()}\n")
        if isinstance(v, list):
            out += [
                f"{i}. {x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)}"
                for i, x in enumerate(v, 1)
            ]
        elif isinstance(v, dict):
            out += [f"- **{a}**: {b}" for a, b in v.items()]
        else:
            out.append(str(v))
        out.append("")
    return "\n".join(out)


def report_of(out: str) -> dict | None:
    """The run AutoDiscovery reported in OUT/report/data.js, or None without one."""
    path = os.path.join(out, "report", "data.js")
    if not os.path.exists(path):
        return None
    raw = read(path)
    try:
        return json.loads(raw[raw.index("=") + 1 :].strip().rstrip(";"))
    except ValueError:
        return None


def write_experiments(out: str) -> dict | None:
    """The run in OUT/report/data.js as files under OUT. Returns the run ({name, status}), or None without one."""
    report = report_of(out)
    if report is None:
        return None
    run, meta = report.get("run", {}), report.get("run", {}).get("run_metadata") or {}

    def text(rel, body):
        os.makedirs(os.path.dirname(os.path.join(out, rel)) or out, exist_ok=True)
        with open(os.path.join(out, rel), "w") as f:
            f.write(body)

    args = _json(os.path.join(out, "args.json"), {}) or {}
    # The intent: the run's own intent.md where it wrote one; else what it was asked (args.json's user_query); else
    # the report's. Never a heading with nothing under it.
    own = os.path.join(out, "intent.md")
    if not (os.path.exists(own) and read(own).strip() not in ("", "# Intent")):
        asked = (args.get("user_query") or meta.get("intent") or "").strip()
        text("intent.md", f"# Intent\n\n{asked or 'No intent recorded.'}\n")
    settings = {
        k: v
        for k in SETTINGS
        for v in [meta.get(k) if meta.get(k) not in (None, "None") else args.get(k)]
        if v not in (None, "None")
    }
    text("settings.json", json.dumps(settings, indent=2) + "\n")
    shutil.rmtree(os.path.join(out, "experiments"), ignore_errors=True)
    for e in report.get("experiments", []):
        n = e["id_in_run"]
        base = f"experiments/{n}"
        text(
            f"{base}/summary.md",
            f"# Experiment {n}\n\n## Hypothesis\n\n{e.get('hypothesis') or ''}\n\n## Belief\n\n"
            f"- Before: {_belief(e.get('prior'))}\n- After: {_belief(e.get('posterior'))}\n"
            f"- Surprise: {e.get('surprise') or 0:+.3f}{' (surprising)' if e.get('is_surprising') else ''}\n",
        )
        text(f"{base}/findings.md", f"# Findings, experiment {n}\n\n{e.get('analysis') or ''}\n")
        text(f"{base}/plan.md", f"# Plan, experiment {n}\n\n{_plan(e.get('experiment_plan'))}\n")
        text(f"{base}/code.py", e.get("code") or "")
        text(f"{base}/output.txt", e.get("code_output") or "")
        text(f"{base}/review.md", f"# Review, experiment {n}\n\n{e.get('review') or ''}\n")
        for i, ro in enumerate(e.get("rich_outputs") or [], 1):
            src = os.path.join(out, "report", ro.get("x-report-figure-url") or "")
            if os.path.isfile(src):
                shutil.copyfile(
                    src, os.path.join(out, base, f"figure-{i}{os.path.splitext(src)[1]}")
                )
    viewer = os.path.join(out, "report", "index.html")
    if os.path.exists(viewer):
        head, end, tail = read(viewer).rpartition("</body>")  # the last: its script holds others
        links = (resources.files("autodiscovery.context") / "links.js").read_text()
        with open(os.path.join(out, "report", "graph.html"), "w") as f:
            # the viewer as it is, with the script that makes its citations links; its embed mode does the rest
            f.write(f"{head}<script>{links}</script>\n{end}{tail}")
    return {"name": run.get("name") or "", "status": run.get("status") or ""}


def _hash(path: str, algo: str = "sha256") -> str:
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _sha256(path: str) -> str:
    return _hash(path)


def given(out: str) -> dict:
    """What an older run in OUT was given: each file of its context (OUT/context or OUT/data/context) with its sha256, recorded in
    OUT/.context/given.json the first time a page is written after the run. Raises SystemExit if the context
    differs from that record, so a run's page never shows a context it was not given. (A run in a workspace
    records its dataset's hash itself: see dataset_changed.)
    """
    now = {}
    ctx = layout(out)["context"]  # OUT/context, or OUT/data/context
    for r, ds, fs in os.walk(ctx):
        ds[:] = [
            d for d in ds if d != "__pycache__"
        ]  # written by the run, when it imports context/lib
        for f in fs:
            full = os.path.join(r, f)
            now[os.path.relpath(full, out)] = _sha256(full)
    path = os.path.join(out, ".context", "given.json")
    if os.path.exists(path):
        record = json.loads(read(path))
        was = record["files"]
        changed = sorted(k for k in was.keys() | now.keys() if was.get(k) != now.get(k))
        if changed:
            raise SystemExit(
                f"auto-discovery: the context in {out} has changed since its run was given it "
                f"({', '.join(changed[:5])}{', ...' if len(changed) > 5 else ''}); the run's page is not "
                "written. Restore the context, or build it into a new --out_dir."
            )
        return record
    args = _json(os.path.join(out, "args.json"), {}) or {}
    record = {
        "recorded": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "note": "The run's context as this page first found it after the run (AutoDiscovery records "
        "no hashes): each file's sha256. The page is not written again once any of them changes.",
        **{k: args[k] for k in ("datalib_dir", "dataset_metadata") if k in args},
        "files": dict(sorted(now.items())),
    }
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(record, f, indent=2)
    return record


def content_hash(dataset: str) -> str:
    """One sha256 over every file a run is given (the dataset's context/ and source/), by path: the hash a run
    records in its .context/dataset.json (the package's content_hash, computed here again: the page imports
    nothing of the build's).
    """
    files = {}
    for given_dir in ("context", "source"):
        for root, dirs, names in os.walk(os.path.join(dataset, given_dir)):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for n in names:
                path = os.path.join(root, n)
                files[os.path.relpath(path, dataset)] = _sha256(path)
    return hashlib.sha256(json.dumps(dict(sorted(files.items()))).encode()).hexdigest()


def dataset_changed(run: str, dataset: str) -> bool:
    """Whether the dataset a run in a workspace used has changed since (the hash in its .context/dataset.json)."""
    rec = _json(os.path.join(run, ".context", "dataset.json"), {}) or {}
    return bool(rec.get("hash")) and rec["hash"] != content_hash(dataset)


def _previews(path: str, rel: str) -> list[dict]:
    """The first rows of each table of a database, as files `rel/<table>`."""
    out = []
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    for (t,) in db.execute(
        "select name from sqlite_master where type='table' order by name"
    ).fetchall():
        cur = db.execute(f'select * from "{t}" limit {PREVIEW_ROWS}')
        rows = [
            [v if isinstance(v, (int, float)) or v is None else str(v)[:80] for v in r]
            for r in cur.fetchall()
        ]
        out.append(
            {
                "path": f"{rel}/{t}",
                "kind": "table",
                "columns": [c[0] for c in cur.description],
                "rows": rows,
                "count": db.execute(f'select count(*) from "{t}"').fetchone()[0],
            }
        )
    db.close()
    return out


# OCR records, read once per process: path -> (mtime, pages)
_ocr_cache: dict[str, tuple[float, list]] = {}


def _ocr_pages(path: str) -> list:
    from . import ocr

    m = os.path.getmtime(path)
    if path not in _ocr_cache or _ocr_cache[path][0] != m:
        _ocr_cache[path] = (m, ocr.load(path))
    return _ocr_cache[path][1]


def _csv_preview(path: str, rel: str) -> dict:
    """The first rows of a .csv or .tsv, as a table like a database's."""
    import csv

    with open(path, newline="", errors="replace") as f:
        rows = csv.reader(f, delimiter="\t" if path.lower().endswith(".tsv") else ",")
        head = next(rows, [])
        first, count = [], 0
        for r in rows:
            count += 1
            if len(first) < PREVIEW_ROWS:
                first.append([v[:80] for v in r])
    return {"path": rel, "kind": "table", "columns": head, "rows": first, "count": count}


# ------------------------------------------------------------------ where things are on disk
def slug_of(out: str) -> str:
    return os.path.basename(os.path.abspath(out))


def workspace_of(out: str) -> str | None:
    """The workspace a run is in (WORKSPACE/runs/<slug> beside WORKSPACE/data/), or None: a run that keeps what it
    was given in itself (OUT/context, OUT/data/context), or is not under runs/, has a page of its own.
    """
    out = os.path.abspath(out)
    root = os.path.dirname(os.path.dirname(out))
    if (
        os.path.basename(os.path.dirname(out)) != "runs"
        or not os.path.isdir(os.path.join(root, "data"))
        or os.path.isdir(os.path.join(out, "context"))
        or os.path.isdir(os.path.join(out, "data", "context"))
    ):
        return None
    return root


def is_dataset(path: str) -> bool:
    return os.path.isfile(os.path.join(path, "context", "metadata.json")) or os.path.isfile(
        os.path.join(path, "context", "context.md")
    )


def dataset_of(out: str) -> tuple[str, str | None]:
    """The dataset a run used: (its name in the page's tree, its folder on disk or None). Data built once and shared
    is <root>/data/<name>/ beside <root>/runs/<slug>/: the run's .context/dataset.json names it (or its args.json,
    whose dataset_metadata is a path in it), else it is the only one there. A run that keeps what it was given in
    itself (OUT/data/... or OUT/context) has no such folder: its data is shown as data/<its slug>/.
    """
    out = os.path.abspath(out)
    root = workspace_of(out)
    if not root:
        return slug_of(out), None
    shared = os.path.join(root, "data")
    names = sorted(d for d in os.listdir(shared) if is_dataset(os.path.join(shared, d)))
    named = (_json(os.path.join(out, ".context", "dataset.json"), {}) or {}).get("name")
    if named in names:
        return named, os.path.join(shared, named)
    args = _json(os.path.join(out, "args.json"), {}) or {}
    said = str(args.get("dataset_metadata") or args.get("datalib_dir") or "")
    for n in names:
        if f"{os.sep}data{os.sep}{n}{os.sep}" in said + os.sep:
            return n, os.path.join(shared, n)
    return (names[0], os.path.join(shared, names[0])) if len(names) == 1 else (slug_of(out), None)


def _dirs(root: str) -> dict[str, str]:
    """A dataset folder's parts: context/, source/ (an older one: data/), lib/ (older), withheld/, and the build's
    state (.context/build.json).
    """
    named = os.path.join(root, "source")
    source = (
        named
        if os.path.isdir(named) or not os.path.isdir(os.path.join(root, "data"))
        else os.path.join(root, "data")
    )
    return {k: os.path.join(root, k) for k in ("context", "lib", "withheld")} | {
        "data": source,
        "state": os.path.join(root, ".context", "build.json"),
        "ocr": os.path.join(root, ".context", "ocr"),
    }


def layout(out: str) -> dict[str, str]:
    """Where what a run was given is, on disk: the shared <root>/data/<name>/{context,source,withheld}; or, in the
    run itself, OUT/data/{...}; or (the first layout) OUT/context with source/ (once data/) and lib/ inside it and
    OUT/withheld. The page's tree is the same for all of them: data/<name>/...
    """
    shared = dataset_of(out)[1]
    root = shared or (
        os.path.join(out, "data") if os.path.isdir(os.path.join(out, "data", "context")) else None
    )
    if root:
        d = _dirs(root)
        if not os.path.isfile(d["state"]):  # an older run kept the build's state in itself
            d["state"] = os.path.join(out, ".context", "build.json")
            d["ocr"] = os.path.join(out, ".context", "ocr")
        return d
    ctx = os.path.join(out, "context")
    named = os.path.join(ctx, "source")
    return {
        "context": ctx,
        "data": named
        if os.path.isdir(named) or not os.path.isdir(os.path.join(ctx, "data"))
        else os.path.join(ctx, "data"),
        "lib": os.path.join(ctx, "lib"),
        "withheld": os.path.join(out, "withheld"),
        "state": os.path.join(out, ".context", "build.json"),
        "ocr": os.path.join(out, ".context", "ocr"),
    }


# ------------------------------------------------------------------ the files
def _add(files: list, full: str, path: str, page_dir: str) -> None:
    ext = os.path.splitext(full)[1].lower()
    if full.lower().endswith(
        ".json.gz"
    ):  # an OCR record: on disk for the build, not on the page (the PDF is)
        return
    if ext in DATABASES:
        files.extend(_previews(full, path))
    elif ext in (".csv", ".tsv"):
        files.append(_csv_preview(full, path))
    elif ext == ".pdf":
        files.append(
            {"path": path, "kind": "pdf", "data": base64.b64encode(pdf_bytes(full)).decode()}
        )
    elif ext in IMAGES:  # linked where it is, beside the page
        rel = os.path.relpath(full, page_dir).replace(os.sep, "/")
        files.append({"path": path, "kind": "image", "src": rel})
    elif ext in LANG:
        files.append({"path": path, "kind": "text", "lang": LANG[ext], "text": read(full)})


def _walk(files, top, to, page_dir, first=(), skip=()):
    for r, ds, fs in os.walk(top):
        ds[:] = [d for d in ds if os.path.join(r, d) not in skip and d != "__pycache__"]
        ds.sort(key=lambda d: (not d.isdigit(), int(d) if d.isdigit() else 0, d))
        rel = os.path.relpath(r, top).replace(os.sep, "/")
        for f in sorted(
            fs,
            # the files named first, the rest by name, an OCR record (a long hash for a name) last
            key=lambda f: (
                next((i for i, p in enumerate(first) if f.startswith(p)), 99),
                f.endswith(".json.gz"),
                f,
            ),
        ):
            to_path = "/".join(p for p in (to, rel, f) if p != ".")
            _add(files, os.path.join(r, f), to_path, page_dir)


def dataset_files(dirs: dict, name: str, page_dir: str) -> list[dict]:
    """A dataset's files in the page's tree, data/<name>/{context,source,lib,withheld}/..."""
    files, data = [], f"data/{name}"
    _walk(
        files,
        dirs["context"],
        f"{data}/context",
        page_dir,
        first=("context.md", "README.md", "metadata.json"),
        skip=(dirs["data"], dirs["lib"]),
    )
    _walk(files, dirs["data"], f"{data}/source", page_dir)
    _walk(files, dirs["lib"], f"{data}/lib", page_dir)
    _walk(
        files,
        dirs["withheld"],
        f"{data}/withheld",
        page_dir,
        first=("results.json", "evidence.json", "papers.json", "snippets.json", "results.md"),
    )
    cost = (_json(dirs["state"], {}) or {}).get("cost")
    if isinstance(
        cost, dict
    ):  # what building it cost: its .context/build.json's own record, as JSON
        files.append(
            {
                "path": f"{data}/usage.json",
                "kind": "text",
                "lang": "json",
                "text": json.dumps(cost, indent=2) + "\n",
            }
        )
    return files


def run_files(out: str, page_dir: str) -> list[dict]:
    """A run's files in the page's tree: runs/<slug>/experiments (the graph), its experiments' folders, intent.md
    and settings.json.
    """
    files, base = [], f"runs/{slug_of(out)}"
    graph = os.path.join(out, "report", "graph.html")
    if os.path.exists(graph):
        # the run's graph is its `experiments` folder's own view
        src = os.path.relpath(graph, page_dir).replace(os.sep, "/")
        files.append({"path": f"{base}/experiments", "kind": "frame", "src": src})
    _walk(
        files,
        os.path.join(out, "experiments"),
        f"{base}/experiments",
        page_dir,
        first=(
            "summary.md",
            "findings.md",
            "figure-",
            "plan.md",
            "code.py",
            "output.txt",
            "review.md",
        ),
    )
    for f in ("intent.md", "settings.json"):
        if os.path.exists(os.path.join(out, f)):
            _add(files, os.path.join(out, f), f"{base}/{f}", page_dir)
    usage = os.path.join(out, "llm_usage_summary.json")
    if os.path.isfile(usage):  # what its models cost: the run's own record
        _add(files, usage, f"{base}/llm_usage_summary.json", page_dir)
    return files


def files_of(out: str) -> list[dict]:
    """The files one run's page shows, in the order it lists them: {path, kind, ...}. `path` is the file's place in
    the page's tree: runs/<slug>/experiments/<n>/..., runs/<slug>/intent.md and data/<name>/{context,source,lib,
    withheld}/..., whichever layout the run has on disk.
    """
    return (
        [{"path": "runs", "kind": "runs"}]
        + run_files(out, out)
        + dataset_files(layout(out), dataset_of(out)[0], out)
    )


# ------------------------------------------------------------------ the cards
def _box(b) -> list[float] | None:
    """A box as four page fractions [x0, y0, x1, y1]: from "x0 y0 x1 y1" or a list."""
    if isinstance(b, str):
        b = b.replace(",", " ").split()
    try:
        v = [round(float(x), 5) for x in b]
    except (TypeError, ValueError):
        return None
    return v if len(v) == 4 else None


def _records(store) -> list[tuple[dict, str | None]]:
    """Every record of a TheoryStore's extraction results, with the document (paper id) it is from."""
    out = []
    results = (store or {}).get("extraction_results") or {}
    for res in results.values() if isinstance(results, dict) else results:
        for rec in (res or {}).get("extracted_data") or []:
            if isinstance(rec, dict) and rec.get("uuid"):
                out.append((rec, res.get("paper_id")))
    return out


def _results(raw) -> list[dict]:
    """withheld/results.json's items: a list of EvidenceRef, or an older {"data": [...]}."""
    items = raw.get("data") if isinstance(raw, dict) else raw
    return [r for r in items or [] if isinstance(r, dict)]


class _Docs:
    """The documents of a dataset: its PDFs, which paper of papers.json each is, its title and its text by page
    (from its OCR record, found by the PDF's SHA-1).
    """

    def __init__(self, dirs: dict, state: dict):
        wdir = dirs["withheld"]
        self.pdfs = (
            sorted(d for d in os.listdir(wdir) if d.lower().endswith(".pdf"))
            if os.path.isdir(wdir)
            else []
        )
        store = _json(os.path.join(wdir, "papers.json"), {}) or {}
        self.papers = store.get("paperstore") or {}
        self.lut = store.get("paperstore_lut") or {}
        self.wdir, self.dirs, self.state = wdir, dirs, state
        self._sha: dict[str, tuple[str, str]] = {}
        self._texts: dict | None = None
        self._blocks: dict = {}

    def sha(self, pdf: str) -> tuple[str, str]:
        if pdf not in self._sha:
            path = os.path.join(self.wdir, pdf)
            self._sha[pdf] = (_hash(path, "sha1"), _hash(path))
        return self._sha[pdf]

    def pdf_of(self, pid) -> str | None:
        """The PDF a paper id names: by its file name or stem, the paper's own urls, its hash; or the only PDF."""
        if pid is None:
            return self.pdfs[0] if len(self.pdfs) == 1 else None
        pid = str(pid)
        for p in self.pdfs:
            if pid in (p, os.path.splitext(p)[0]):
                return p
        paper = self.papers.get(pid) or self.papers.get(self.lut.get(pid, "")) or {}
        for u in [paper.get("pdf"), paper.get("file"), *(paper.get("paper_urls") or [])]:
            if u and os.path.basename(str(u)) in self.pdfs:
                return os.path.basename(str(u))
        for p in self.pdfs:
            if pid in self.sha(p):
                return p
        return self.pdfs[0] if len(self.pdfs) == 1 else None

    def title(self, pdf: str) -> str | None:
        for key, paper in self.papers.items():
            if isinstance(paper, dict) and paper.get("title") and self.pdf_of(key) == pdf:
                return paper["title"]
        return ((self.state.get("dataset") or {}).get("titles") or {}).get(pdf)

    def records(self) -> dict[str, str]:
        """PDF -> its OCR record: one in withheld/ (an older build: .context/ocr) whose sha1 is the PDF's."""
        from . import ocr

        found = {}
        for d in (self.wdir, self.dirs.get("ocr") or ""):
            if not os.path.isdir(d):
                continue
            for f in sorted(os.listdir(d)):
                if not f.endswith(".json.gz") or len(found) == len(self.pdfs):
                    continue
                path, stem = os.path.join(d, f), f[: -len(".json.gz")]
                match = [p for p in self.pdfs if p not in found and stem == self.sha(p)[0]]
                if not match:
                    try:
                        sha1 = ocr.record_sha1(path)
                    except ValueError:
                        continue
                    match = [p for p in self.pdfs if p not in found and sha1 == self.sha(p)[0]]
                for p in match[:1]:
                    found[p] = path
        for doc, d in (self.state.get("documents") or {}).items():  # an older build said which
            for top in (self.dirs.get("ocr") or "", self.wdir):
                path = os.path.join(top, (d or {}).get("ocr") or "")
                if doc not in found and (d or {}).get("ocr") and os.path.isfile(path):
                    found[doc] = path
        return found

    def texts(self) -> dict[str, list[str]]:
        """Each document's text by page, as its OCR record reads it (page furniture left out, blocks apart by a
        blank line): {doc: [page 1, page 2, ...]}.
        """
        from . import ocr

        if self._texts is None:
            self._texts = {}
            for doc, path in self.records().items():
                try:
                    pages = _ocr_pages(path)
                except Exception:
                    continue
                self._texts[doc] = [
                    "\n\n".join(b.text for b in p.blocks if b.label not in ocr.FURNITURE and b.text)
                    for p in pages
                ]
                self._blocks[doc] = {
                    (p.number, b.block_id): list(b.box) for p in pages for b in p.blocks
                }
        return self._texts

    def block(self, doc: str, page, k) -> list[float] | None:
        self.texts()
        try:
            return self._blocks.get(doc, {}).get((int(page), int(k)))
        except (TypeError, ValueError):
            return None


def _place(tree: str, docs: _Docs, pid, rec: dict) -> dict:
    """Where a record is: its PDF, page and boxes (from withheld/evidence.json; else its OCR block's box)."""
    doc, page = docs.pdf_of(pid if pid is not None else rec.get("doc")), rec.get("page")
    if not doc or page in (None, ""):
        return {}
    boxes = [b for b in (_box(x) for x in rec.get("boxes") or []) if b]
    if not boxes and rec.get("ocr_block") is not None:
        k = rec["ocr_block"]
        if isinstance(k, str):
            k = (re.findall(r"\d+", k) or [None])[-1]
        b = docs.block(doc, page, k)
        boxes = [b] if b else []
    if not boxes:
        return {}
    return {"pdf": f"{tree}/withheld/{doc}", "page": int(page), "boxes": boxes}


def _evidence_cards(dirs: dict, tree: str, docs: _Docs) -> dict:
    """The cards of a dataset built as evidence (context/evidence.json): each record E#, given or withheld whole,
    and each removed sentence R# of withheld/results.json.
    """
    ctx = _json(os.path.join(dirs["context"], "evidence.json"))
    if ctx is None:
        return {}
    held = _records(_json(os.path.join(dirs["withheld"], "evidence.json")))
    wh = {rec["uuid"]: (rec, pid) for rec, pid in held}
    results = _results(_json(os.path.join(dirs["withheld"], "results.json"), []))
    why: dict[str, list[str]] = {}
    for r in results:
        for u in r.get("uuids") or []:
            why.setdefault(u, []).append(r.get("text") or "")
    cards = {}
    for rec, pid in _records(ctx):
        uid = rec["uuid"]
        full, wpid = wh.get(uid, (rec, pid))
        cards[uid] = {
            "kind": "snippet",
            "file": f"{tree}/context/evidence.json",
            "text": str(rec.get("text") or ""),
            "topic": rec.get("topic"),
            "section": rec.get("section") or full.get("section"),
            "page": rec.get("page") if rec.get("page") is not None else full.get("page"),
            **({"table": True} if (rec.get("kind") or full.get("kind")) == "table" else {}),
            **_place(tree, docs, pid if pid is not None else wpid, full),
        }
    for uid, (rec, pid) in wh.items():  # nothing of it is left in context/: withheld whole
        if uid in cards:
            continue
        cards[uid] = {
            "kind": "withheld",
            "file": f"{tree}/withheld/evidence.json",
            "text": str(rec.get("text") or ""),
            "topic": rec.get("topic"),
            "section": rec.get("section"),
            "page": rec.get("page"),
            "why": "; ".join(w for w in why.get(uid, []) if w),
            **_place(tree, docs, pid, rec),
        }
    for i, r in enumerate(results, 1):
        rid = str(r.get("id") or f"R{i}")
        sid = next(iter(r.get("uuids") or []), None)
        own = cards.get(sid) or {}
        cards[rid] = {
            "kind": "removed",
            "file": f"{tree}/withheld/results.json",
            "text": str(r.get("sentence") or ""),
            "why": str(r.get("text") or ""),
            "stage": str(r.get("stage") or ""),
            "snippet": sid,
            "marker": r.get("marker"),
            **{k: own[k] for k in ("pdf", "page", "boxes") if k in own},
        }
    return cards


def dataset_cards(
    dirs: dict, tree: str, state: dict | None = None, docs: _Docs | None = None
) -> dict:
    """What a citation shows: each passage E#, measurement P# and removed sentence R# of a dataset, read from the
    files that hold them (its evidence; an older build's snippet files, results and build state).
    """
    if state is None:
        state = _json(dirs["state"], {}) or {}
    docs = docs or _Docs(dirs, state)
    cards = _evidence_cards(dirs, tree, docs)
    ctx = dirs["context"]
    placed = state.get("snippets") or {}
    removed_state = state.get("removed") or []

    def where(at):
        if not at or not at.get("doc") or not at.get("box"):
            return {}
        return {"pdf": f"{tree}/withheld/{at['doc']}", "page": at["page"], "boxes": [at["box"]]}

    # an older build: one snippets.json, each item with its topic; or (before that) a file per topic
    sdir, one = os.path.join(ctx, "snippets"), os.path.join(ctx, "snippets.json")
    sources = [("snippets.json", one)] if os.path.exists(one) else []
    sources += [
        (f"snippets/{f}", os.path.join(sdir, f))
        for f in (sorted(os.listdir(sdir)) if os.path.isdir(sdir) else [])
    ]
    for f, full in sources:
        for item in (_json(full, {}) or {}).get("data") or []:
            at = placed.get(item["id"])
            cards.setdefault(
                item["id"],
                {
                    "kind": "snippet",
                    "file": f"{tree}/context/{f}",
                    "text": item["snippet"]["text"],
                    "topic": item.get("topic"),
                    # the heading above it: in the build's state; an older build has it in the snippet file
                    "section": (at or {}).get("section") or item["snippet"].get("section"),
                    "page": item.get("page"),
                    **where(at),
                },
            )
    # an older build's withheld/*.json in the snippet files' shape: snippets kept from the run whole, and removed
    # sentences (each with the snippet it came from, why, the stage and its mark)
    wdir, why = dirs["withheld"], {r.get("snippet"): r.get("why") for r in removed_state}
    for f in sorted(os.listdir(wdir)) if os.path.isdir(wdir) else []:
        if not f.endswith(".json") or f in ("evidence.json", "papers.json"):
            continue
        raw = _json(os.path.join(wdir, f))
        if not isinstance(raw, dict) or not isinstance(raw.get("data"), list):
            continue
        for item in raw["data"]:
            if not isinstance(item, dict) or "id" not in item or item["id"] in cards:
                continue
            if isinstance(item.get("snippet"), str) or "marker" in item or "from" in item:
                rec = next((r for r in removed_state if r.get("id") == item["id"]), None) or {}
                text = item.get("text") if isinstance(item.get("text"), str) else None
                if text is None and isinstance(item.get("snippet"), dict):
                    text = item["snippet"].get("text")
                sid = item.get("from") or (
                    item["snippet"] if isinstance(item.get("snippet"), str) else None
                )
                sid = sid or rec.get("snippet")
                own = {
                    k: v for k, v in (cards.get(sid) or {}).items() if k in ("pdf", "page", "boxes")
                }
                cards[item["id"]] = {
                    "kind": "removed",
                    "file": f"{tree}/withheld/{f}",
                    "text": text or rec.get("text") or "",
                    "why": item.get("why") or rec.get("why") or "",
                    "stage": item.get("stage") or rec.get("stage") or "",
                    "snippet": sid,
                    "marker": item.get("marker"),
                    **(where(rec) or own),
                }
                continue
            at = placed.get(item["id"])
            cards[item["id"]] = {
                "kind": "withheld",
                "file": f"{tree}/withheld/{f}",
                "text": item["snippet"]["text"],
                "topic": item.get("topic"),
                "section": (at or {}).get("section") or item["snippet"].get("section"),
                "page": item.get("page"),
                "why": item.get("why") or why.get(item["id"]) or "",
                **where(at),
            }
    meta = _json(os.path.join(ctx, "metadata.json"), {}) or {}
    for d in meta.get("datasets") or []:
        for pid, body in re.findall(r"(?m)^- (P\d+): (.*)$", (d or {}).get("description") or ""):
            cards[pid] = {
                "kind": "measurement",
                "file": f"{tree}/context/metadata.json",
                "text": body,
            }
    results = os.path.join(dirs["withheld"], "results.md")
    by_id = {r.get("id"): r for r in removed_state}
    for rid, head, body in (
        re.findall(r"(?m)^## (R\d+)\n\n(.*)\n\n((?:> .*\n?)+)", read(results))
        if os.path.exists(results)
        else []
    ):
        r, named = by_id.get(rid) or {}, re.match(r"from (E\d+)", head)
        cards.setdefault(  # (a results.json that lists it has said more)
            rid,
            {
                "kind": "removed",
                "file": f"{tree}/withheld/results.md",
                "text": re.sub(r"(?m)^> ", "", body).strip(),
                "why": head,
                "stage": r.get("stage") or "",
                "snippet": r.get("snippet") or (named[1] if named else None),
                **where(r),
            },
        )
    # each snippet's removed sentences, in the order of its marks: what a mark shows when a person opens it
    by_snippet: dict[str, list] = {}
    for rid, c in cards.items():
        if c["kind"] == "removed" and c.get("snippet") in cards:
            n = int(re.sub(r"\D", "", rid) or 0)
            by_snippet.setdefault(c["snippet"], []).append((c.get("marker"), n, rid))
    for sid, found in by_snippet.items():
        cards[sid]["removed"] = [
            {
                "id": rid,
                "text": cards[rid]["text"],
                "why": re.sub(r"^from E\d+ · page \d+ · ", "", cards[rid]["why"]),
                "stage": cards[rid].get("stage") or "",
            }
            for _, _, rid in sorted(
                found,
                key=lambda x: (
                    not isinstance(x[0], int),
                    x[0] if isinstance(x[0], int) else 0,
                    x[1],
                ),
            )
        ]
    return cards


def cards_of(out: str) -> dict:
    """The cards of the dataset a run used (see dataset_cards)."""
    return dataset_cards(layout(out), f"data/{dataset_of(out)[0]}")


def _ws(s: str) -> str:
    return re.sub(r"\s+", " ", s)


def _span(page_text: str, text: str) -> list[int] | None:
    """Where a quote sits in its page's text with whitespace collapsed (the reader's text view marks it there):
    its pieces around removed sentences, found in order, from the first's start to the last's end.
    """
    flat, at, span = _ws(page_text), 0, None
    for piece in (p for p in (_ws(x).strip() for x in text.split(MARK)) if p):
        i = flat.find(piece, at)
        if i < 0:
            return None
        span = [span[0] if span else i, i + len(piece)]
        at = i + len(piece)
    return span


def _description(dirs: dict) -> tuple[str, str]:
    """(the file it is in, the description every agent reads): metadata.json's `description`; in a run of before
    that, context.md (the same text, kept as a file of its own).
    """
    ctx = dirs["context"]
    md, meta = os.path.join(ctx, "context.md"), os.path.join(ctx, "metadata.json")
    if os.path.exists(md):
        return "context.md", read(md)
    return "metadata.json", ((_json(meta, {}) or {}).get("description") or "")


def description_of(out: str) -> str:
    return _description(layout(out))[1]


def summary_of(description: str) -> str:
    """The writer's summary: the description before its "All snippets" section, which lists every passage."""
    m = ALL_SNIPPETS.search(description)
    return description[: m.start()] if m else description


def cited(text: str) -> dict[str, int]:
    """Each id a text cites and how often (as page.js counts: each citation in brackets)."""
    out: dict[str, int] = {}
    for m in CITE_GROUP.finditer(text):
        for i in re.findall(REF, m.group(1)):
            out[i] = out.get(i, 0) + 1
    return out


def uses_of(files: list[dict], slug: str) -> dict[str, list[int]]:
    """What a run's experiments cite: id -> the experiments (by number) whose files cite it. Pink in the page."""
    base, uses = f"runs/{slug}/experiments/", {}
    for f in files:
        if f["kind"] != "text" or not f["path"].startswith(base):
            continue
        n = f["path"][len(base) :].split("/")[0]
        if not n.isdigit():
            continue
        for i in cited(f["text"]):
            if int(n) not in uses.setdefault(i, []):
                uses[i].append(int(n))
    return {k: sorted(v) for k, v in uses.items()}


def dataset_reader(
    dirs: dict, cards: dict, title: str, state: dict | None = None, docs: _Docs | None = None
) -> dict:
    """The PDF reader's data for a dataset, as the card the prototype's reader (reader/card-page.js) reads from a
    data bundle: each passage with its document, page, boxes and place in the page's text; each measurement; the
    removed sentences in order (the reader finds R<n> as the n-th); the summary's sentences, each with what it
    cites; and each document's text by page. A passage's lines on its page are found by the page, from the PDF's
    text layer, inside its boxes.
    """
    if state is None:
        state = _json(dirs["state"], {}) or {}
    docs = docs or _Docs(dirs, state)
    texts = docs.texts()
    cites, results, units, unit_pages = {}, [], {}, {}
    for doc, pages in texts.items():
        for n, t in enumerate(pages, 1):
            units[f"{doc}#{n}"], unit_pages[f"{doc}#{n}"] = t, n

    def placed(c):
        if not c.get("pdf"):
            return {}
        boxes = [list(b) for b in c["boxes"]]
        return {"source": c["pdf"].rsplit("/", 1)[1], "page": c["page"], "boxes": boxes}

    for cid, c in cards.items():
        if c["kind"] == "measurement":
            cites[cid] = {"text": c["text"], "measured": True}
        elif c["kind"] in ("snippet", "withheld"):
            item = {
                "text": c["text"],
                "topic": c.get("topic"),
                "section": c.get("section"),
                "file": c["file"],
                **placed(c),
            }
            if c["kind"] == "withheld":
                item.update(withheld=True, why=c.get("why") or "")
            if c.get("removed"):
                item["removed"] = c["removed"]
            if item.get("source"):
                doc, page = item["source"], item["page"]
                item.update(at=f"page {page}", unit=f"{doc}#{page}")
                pages = texts.get(doc) or []
                span = _span(pages[page - 1], c["text"]) if 0 < page <= len(pages) else None
                if span:
                    item["span"] = span
            cites[cid] = item
    recorded = {r.get("id"): r for r in state.get("removed") or []}
    removed = [k for k in cards if cards[k]["kind"] == "removed" and re.fullmatch(r"R\d+", k)]
    for rid in sorted(removed, key=lambda r: int(r[1:])):
        c, r = cards[rid], recorded.get(rid, {})
        while len(results) < int(rid[1:]) - 1:
            results.append({"text": ""})
        stage = c.get("stage") or r.get("stage") or "writer"
        rn = re.search(r"(?:round|pass) (\d+)", stage)
        head = re.match(
            r"from (E\d+) · page \d+ · (.*)", c.get("why") or ""
        )  # results.md: "from E16 · page 48 · why"
        results.append(
            {
                "id": rid,
                "text": c["text"],
                "why": (head[2] if head else c.get("why") or "") or r.get("why") or "",
                "stage": stage,
                "by": "audit" if stage.startswith(("reviewer", "audit")) else "filter",
                "round": int(rn[1]) if rn else None,
                "where": "literature",
                "file": c["file"],
                "excerpt": c.get("snippet") or r.get("snippet") or (head[1] if head else None),
                **placed(c),
            }
        )
    context = []
    for part in re.split(r"(?m)^## ", summary_of(_description(dirs)[1]))[1:]:
        head, _, body = part.partition("\n")
        sents = re.split(r"(?<=\])\s+(?=\S)", _ws(body).strip()) if body.strip() else []
        context.append(
            {
                "h": head.strip(),
                "s": [
                    {
                        "t": t,
                        "c": [
                            i for m in CITE_GROUP.finditer(t) for i in re.findall(REF, m.group(1))
                        ],
                    }
                    for t in sents
                ],
            }
        )
    return {
        "id": title,
        "title": title,
        "version": "",
        # a document by its printed title where the build read one (withheld from agents, not from people)
        "sources": {
            d: {"label": docs.title(d) or d, "kind": "document", "pdf": d} for d in docs.pdfs
        },
        "cites": cites,
        "results": results,
        "context": context,
        "units": units,
        "unit_pages": unit_pages,
    }


def reader_of(out: str, cards: dict, title: str) -> dict:
    return dataset_reader(layout(out), cards, title)


# ------------------------------------------------------------------ the libraries and fonts
def _fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=15) as r:
        return r.read()


# libraries that could not be fetched (cache, package): not tried again by this process
_unfetched: set[tuple[str, str]] = set()


def _cached(package: str, version: str, sha256: str, keep: tuple[str, ...]) -> str:
    """The files of an npm package the page needs, in the cache: fetched once, checked against its pin."""
    dest = os.path.join(CACHE, f"{package}-{version}")
    if not os.path.isdir(dest):
        body = _fetch(f"https://registry.npmjs.org/{package}/-/{package}-{version}.tgz")
        if hashlib.sha256(body).hexdigest() != sha256:
            raise ValueError("the download is not the pinned tarball")
        os.makedirs(CACHE, exist_ok=True)
        part = tempfile.mkdtemp(dir=CACHE, prefix=f".{package}-{version}.")  # this process's own
        try:
            with tarfile.open(fileobj=io.BytesIO(body)) as tar:
                members = [m for m in tar.getmembers() if m.isfile()]
                for m in members:
                    m.name = m.name.removeprefix("package/")
                tar.extractall(part, [m for m in members if m.name.startswith(keep)], filter="data")
            os.rename(part, dest)
        except OSError:
            if not os.path.isdir(
                dest
            ):  # another process put it there first: that is the same files
                raise
        finally:
            shutil.rmtree(part, ignore_errors=True)
    return dest


def libs(out: str) -> dict:
    """Monaco and pdf.js, copied into OUT/lib from the cache: their links, relative to the page. A library that
    cannot be fetched is linked on cdnjs instead, and the page then needs a network connection for it.
    """
    links = {}
    for name, (package, version, sha256, keep, linked) in LIBS.items():
        if (CACHE, package) in _unfetched:
            links[name] = CDN[name]
            continue
        try:
            src = _cached(package, version, sha256, keep)
        except (OSError, ValueError, tarfile.TarError) as e:
            _unfetched.add((CACHE, package))
            print(
                f"warning: {package} {version} could not be fetched ({e}); the page loads it from "
                "cdnjs, so needs a network connection",
                file=sys.stderr,
            )
            links[name] = CDN[name]
            continue
        rel = f"lib/{package}-{version}"
        if not os.path.isdir(os.path.join(out, rel)):
            os.makedirs(os.path.join(out, "lib"), exist_ok=True)
            part = tempfile.mkdtemp(dir=os.path.join(out, "lib"), prefix=f".{package}.")
            try:  # copied whole, then put in place: several runs may copy it at once
                shutil.copytree(src, os.path.join(part, "x"))
                os.rename(os.path.join(part, "x"), os.path.join(out, rel))
            except OSError:
                if not os.path.isdir(os.path.join(out, rel)):
                    raise
            finally:
                shutil.rmtree(part, ignore_errors=True)
        links[name] = f"{rel}/{linked}"
    return links


# AutoDiscovery's built viewer (report.VIEWER_HTML; this module imports nothing of the run's)
VIEWER = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "report_viewer", "index.html"
)
FONT_LINK = '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Manrope:wght@400;700&display=swap">'


def fonts(out: str) -> str:
    """Manrope as AutoDiscovery's viewer carries it: its two @font-face rules, the fonts inside them, so the page
    looks the same with no network. Where no built viewer is at hand, a link to the font.
    """
    for path in (os.path.join(out, "report", "index.html"), VIEWER):
        if os.path.exists(path):
            rules = re.findall(r"@font-face\s*\{[^{}]*font-family:\s*Manrope[^{}]*\}", read(path))
            if rules:
                return '<style id="fonts">' + "".join(rules) + "</style>"
    return FONT_LINK


# ------------------------------------------------------------------ what models cost
USAGE_KEYS = {  # each field of a usage record, by the names a record may give it
    "calls": ("calls",),
    "prompt": ("prompt_tokens", "input_tokens"),
    "cached": (
        "cached_prompt_tokens",
        "cached_tokens",
        "prompt_tokens_cached",
        "cache_read_tokens",
    ),
    "completion": ("completion_tokens", "output_tokens"),
    "usd": ("usd", "cost_usd", "dollars", "total_usd", "cost"),
}


def _usage_row(label: str, d) -> list:
    """[label, calls, prompt tokens, cached prompt tokens, completion tokens, dollars]: None where not recorded."""
    d = d if isinstance(d, dict) else {}

    def get(k):
        v = next((d[n] for n in USAGE_KEYS[k] if isinstance(d.get(n), (int, float))), None)
        return round(v, 4) if isinstance(v, float) else v

    return [label] + [get(k) for k in ("calls", "prompt", "cached", "completion", "usd")]


def run_usage(out: str) -> dict | None:
    """What a run's models cost (its llm_usage_summary.json): {rows: [[label, calls, prompt, cached, completion,
    usd]], total}, the total last; None without a record.
    """
    s = _json(os.path.join(out, "llm_usage_summary.json"))
    if not isinstance(s, dict):
        return None
    rows = [_usage_row(m, v) for m, v in sorted((s.get("by_model") or {}).items())]
    total = _usage_row("Total", s.get("totals") or {})
    return {"rows": rows + [total], "total": total}


def _run_entry(out: str, files: list[dict] | None = None, dataset: str | None = None) -> dict:
    report = report_of(out) or {}
    run = report.get("run") or {}
    entry = {
        "slug": slug_of(out),
        "name": run.get("name") or "",
        "status": (run.get("status") or "no run").capitalize(),
        "experiments": len(report.get("experiments") or []),
    }
    if dataset is not None:
        entry["dataset"] = dataset
    usage = run_usage(out)
    if usage:
        entry["cost"] = usage["total"]
    if files is not None:
        entry["uses"] = uses_of(files, entry["slug"])
    return entry


def runs_of(out: str) -> list[dict]:
    """The runs in an older run's folder, OUT among them: each directory there with a context built from
    documents, as {slug, name, status, experiments, has}. Its page lists them under `runs/`; each has its own page.
    """
    parent, runs = os.path.dirname(os.path.abspath(out)), []
    for d in sorted(os.listdir(parent)):
        if not os.path.isfile(os.path.join(parent, d, ".context", "build.json")):
            continue
        entry = _run_entry(os.path.join(parent, d))
        # what it has at its top, for its folder in another run's page (its data is each page's own data/)
        entry["has"] = [
            k
            for k, there in (
                ("experiments", bool(report_of(os.path.join(parent, d)))),
                ("intent.md", os.path.isfile(os.path.join(parent, d, "intent.md"))),
                ("settings.json", os.path.isfile(os.path.join(parent, d, "settings.json"))),
            )
            if there
        ]
        runs.append(entry)
    return runs


def _ours(path: str) -> bool:
    """Whether a file is a page (or a runs index) this tool wrote."""
    try:
        t = read(path)
    except OSError:
        return False
    return MADE_BY in t or ('id="explorer"' in t and 'id="data"' in t and "Resize file tree" in t)


def write_runs(out: str) -> str | None:
    """OUT/../index.html, beside older runs: the way in to the folder's runs. It holds no list of its own: it opens
    the page of the run written last, on its `runs` view. Not written over a file this tool did not write.
    Returns its path, or None.
    """
    parent = os.path.dirname(os.path.abspath(out))
    path = os.path.join(parent, "index.html")
    if os.path.exists(path) and MADE_BY not in read(path):
        return None
    to = html.escape(f"{slug_of(out)}/index.html#/runs")
    with open(path, "w") as f:
        f.write(
            f'<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n{MADE_BY}\n'
            f'<meta http-equiv="refresh" content="0; url={to}">\n<title>Runs</title>\n</head>\n'
            f'<body>\n<p><a href="{to}">Runs</a></p>\n</body>\n</html>\n'
        )
    return path


# ------------------------------------------------------------------ the page
def _dataset_entry(dirs: dict, name: str, files: list[dict]) -> tuple[dict, dict | None]:
    """A dataset's part of the page's data: its cards, the description's file and what its summary cites (green);
    and its reader's card (None without a PDF).
    """
    state = _json(dirs["state"], {}) or {}
    docs, tree = _Docs(dirs, state), f"data/{name}"
    cards = dataset_cards(dirs, tree, state, docs)
    desc_file, desc = _description(dirs)
    entry = {
        "cards": cards,
        "desc": f"{tree}/context/{desc_file}",
        "cited": cited(summary_of(desc)),
    }
    pdfs = any(f["kind"] == "pdf" and f["path"].startswith(tree + "/") for f in files)
    return entry, dataset_reader(dirs, cards, name, state, docs) if pdfs else None


def _atomic(path: str, text: str) -> None:
    """Write a file whole, then put it in place: a reader never opens it half written, and of several processes
    writing it at once the last one's is what stays.
    """
    fd, part = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".page.", suffix=".part")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.chmod(part, 0o644)
        os.replace(part, path)
    except BaseException:
        if os.path.exists(part):
            os.remove(part)
        raise


def _reader_code() -> dict:
    """The prototype's PDF reader, as it was (reader/), for the frames the page writes: its body, styles and code."""
    here = resources.files("autodiscovery.context")
    body = (here / "reader" / "card.html").read_text().split("<body>")[1].split("</body>")[0]
    return {
        "body": re.sub(r"(?s)<!--.*?-->|<noscript>.*?</noscript>|<script[^>]*></script>", "", body),
        "css": (here / "reader" / "card.css").read_text(),
        "js": [(here / "reader" / f).read_text() for f in READER_JS],
    }


def _render(page_dir: str, data: dict, title: str, readers: dict, version: str = "") -> str:
    here = resources.files("autodiscovery.context")
    if readers or data.get("workspace"):
        data["reader"] = _reader_code()
        for name, card in readers.items():
            data["datasets"][name]["reader"] = card
    stamp = f'\n<meta name="{VERSION_META}" content="{version}">' if version else ""
    # Python's colours: a small Monarch grammar of the page's own (python-tokens.json), as Monaco's own Python
    # grammar loses its place at an f-string's {...}, a triple-quoted one most of all
    data["python"] = json.loads((here / "python-tokens.json").read_text())
    page = (here / "page.html").read_text()
    for key, value in (
        ("{{title}}", title.replace("<", "&lt;")),
        ("{{made_by}}", MADE_BY + stamp),
        ("{{fonts}}", fonts(page_dir)),
        ("{{logo}}", (here / "logo.svg").read_text().strip()),
        ("{{css}}", (here / "page.css").read_text()),
        ("{{cardview}}", (here / "reader" / "cardview.js").read_text()),
        ("{{js}}", (here / "page.js").read_text()),
        (  # no "<" at all, so no text in the data can end or restart its script element
            "{{data}}",
            json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c"),
        ),
    ):
        page = page.replace(key, value)
    path = os.path.join(page_dir, "index.html")
    _atomic(path, page)
    return path


# ------------------------------------------------------------------ a workspace: a shell and a file per writer
# WORKSPACE/index.html is the shell (the page's code and styles, no data); each writer owns its own data file:
# data/<name>/page.js (a dataset's, written when it is built), runs/<slug>/page.js (a run's, rewritten by that run
# as it goes) and runs/index.js (the runs, rebuilt from a scan of runs/ by whichever run writes last). The shell
# loads them as scripts, so the page still opens from disk, each when it is first needed.
API = "AUTODISCOVERY_PAGE"
VERSION_META = "autodiscovery-page"


def _call(fn: str, arg) -> str:
    """One line of a data file: a call of the page's loader with JSON (no line break in it, so the first line of a
    file can be read alone).
    """
    return (
        f"window.{API}&&{API}.{fn}({json.dumps(arg, ensure_ascii=False, separators=(',', ':'))});\n"
    )


def _first_call(path: str, fn: str):
    """The argument of a data file's first line, `fn(...)`; None where there is none."""
    try:
        with open(path, errors="replace") as f:
            line = f.readline().rstrip()
    except OSError:
        return None
    head = f"window.{API}&&{API}.{fn}("
    if not line.startswith(head) or not line.endswith(");"):
        return None
    try:
        return json.loads(line[len(head) : -2])
    except ValueError:
        return None


def shell_version(root: str) -> str:
    """What the shell is: a hash of the page's code, styles, fonts and libraries. The shell is written again only
    when it changes.
    """
    here = resources.files("autodiscovery.context")
    h = hashlib.sha256()
    for f in (
        "page.html",
        "page.css",
        "page.js",
        "python-tokens.json",
        "logo.svg",
        "reader/cardview.js",
        "reader/card.css",
        "reader/card.html",
    ):
        h.update((here / f).read_bytes())
    for f in READER_JS:
        h.update((here / "reader" / f).read_bytes())
    h.update(fonts(root).encode())
    h.update(json.dumps(libs(root), sort_keys=True).encode())
    return h.hexdigest()[:16]


def write_shell(root: str) -> str:
    """WORKSPACE/index.html: the page's code, styles, the viewer's fonts and the libraries, and no data. Written
    when it is missing or the page's code has changed (its version); never over a file this tool did not write.
    """
    root = os.path.abspath(root)
    path = os.path.join(root, "index.html")
    version = shell_version(root)
    if os.path.exists(path):
        if not _ours(path):
            raise SystemExit(
                f"auto-discovery: {path} is not a page auto-discovery wrote; it is left as it is"
            )
        if f'<meta name="{VERSION_META}" content="{version}">' in read(path):
            return path
    data = {
        "title": os.path.basename(root),
        "workspace": True,
        "version": version,
        "libs": libs(root),
        "datasets": {},
    }
    return _render(root, data, "AutoDiscovery", {}, version)


def _stamp(top: str, parts=("context", "source", "withheld", ".context/build.json")) -> str:
    """A cheap stamp of what is under a folder: each file's path, size and time."""
    h = hashlib.sha256()
    for part in parts:
        p = os.path.join(top, part)
        walk = (
            [(os.path.dirname(p), [], [os.path.basename(p)])] if os.path.isfile(p) else os.walk(p)
        )
        for r, ds, fs in walk:
            ds.sort()
            for f in sorted(fs):
                st = os.stat(os.path.join(r, f))
                rel = os.path.relpath(os.path.join(r, f), top)
                h.update(f"{rel}:{st.st_size}:{st.st_mtime_ns}\n".encode())
    return h.hexdigest()[:16]


_hashes: dict[tuple[str, str], str] = {}


def _changed(run: str, dataset: str) -> bool:
    """dataset_changed, with the dataset's hash computed once per process for what it holds (by its stamp)."""
    rec = _json(os.path.join(run, ".context", "dataset.json"), {}) or {}
    if not rec.get("hash"):
        return False
    key = (dataset, _stamp(dataset, ("context", "source")))
    if key not in _hashes:
        _hashes[key] = content_hash(dataset)
    return rec["hash"] != _hashes[key]


def write_dataset_page(dataset: str, root: str | None = None, only_if_missing: bool = False) -> str:
    """data/<name>/page.js: a dataset's part of the workspace's page (its files, the PDFs among them, its cards,
    what its summary cites, its reader's data). Its first line, `datasetIndex`, is light: the files' paths, for the
    tree and runs/index.js. Written when the dataset is built, or when missing; not again while it is unchanged.
    """
    dataset = os.path.abspath(dataset)
    root = root or os.path.dirname(os.path.dirname(dataset))
    name, path = os.path.basename(dataset), os.path.join(dataset, "page.js")
    if os.path.exists(path) and only_if_missing:
        return path
    # what it holds, and the code that wrote it (a change to how the page reads a dataset writes it again)
    stamp = _stamp(dataset) + _hash(os.path.abspath(__file__))[:8]
    if os.path.exists(path) and (_first_call(path, "datasetIndex") or {}).get("stamp") == stamp:
        return path
    dirs = _dirs(dataset)
    files = dataset_files(dirs, name, root)
    entry, card = _dataset_entry(dirs, name, files)
    if card:
        entry["reader"] = card
    index = {"name": name, "stamp": stamp, "paths": [[f["path"], f["kind"]] for f in files]}
    body = {"name": name, "files": files, **entry}
    _atomic(path, _call("datasetIndex", index) + _call("dataset", body))
    return path


def write_run_page(out: str, root: str | None = None) -> str:
    """runs/<slug>/page.js: a run's part of the workspace's page (its experiments as files, its graph, what its
    experiments cite, its cost, its status). Its first line, `runIndex`, is the run's entry in runs/index.js. A run
    whose dataset has changed since it used it has no files there: it is listed, not shown.
    """
    out = os.path.abspath(out)
    root = root or workspace_of(out)
    name, folder = dataset_of(out)
    report = os.path.join(out, "report", "data.js")
    changed = bool(folder) and _changed(out, folder)
    if changed:
        print(
            f"warning: the dataset data/{name} has changed since the run {slug_of(out)} used it; "
            "the page lists the run but does not show it",
            file=sys.stderr,
        )
    files = [] if changed else run_files(out, root)
    entry = _run_entry(out, files, name if folder else None) | {
        "updated": os.path.getmtime(report) if os.path.isfile(report) else 0,
        "paths": [[f["path"], f["kind"]] for f in files],
    }
    if changed:
        entry |= {"changed": True, "uses": {}}
    path = os.path.join(out, "page.js")
    _atomic(path, _call("runIndex", entry) + _call("run", {"slug": entry["slug"], "files": files}))
    return path


def _runs_in(root: str) -> list[str]:
    top = os.path.join(root, "runs")
    return [
        os.path.join(top, d)
        for d in (sorted(os.listdir(top)) if os.path.isdir(top) else [])
        if os.path.isfile(os.path.join(top, d, "report", "data.js"))
        or os.path.isfile(os.path.join(top, d, ".context", "dataset.json"))
    ]


def write_runs_index(root: str) -> str:
    """runs/index.js: every run (its entry, the first line of its page.js) and every dataset (the paths of its files,
    the first line of its page.js, and the latest run on it). Rebuilt from a scan by whichever writer comes last and
    put in place whole, so the last writer's is always right.
    """
    root = os.path.abspath(root)
    runs, datasets = [], {}
    for out in _runs_in(root):
        entry = _first_call(os.path.join(out, "page.js"), "runIndex")
        if not entry:  # a run that has not written its page.js yet: listed, its files to come
            report = os.path.join(out, "report", "data.js")
            entry = _run_entry(out) | {
                "updated": os.path.getmtime(report) if os.path.isfile(report) else 0,
                "paths": [],
            }
        runs.append(entry)
    data_dir = os.path.join(root, "data")
    for name in sorted(os.listdir(data_dir)) if os.path.isdir(data_dir) else []:
        if not is_dataset(os.path.join(data_dir, name)):
            continue
        index = _first_call(os.path.join(data_dir, name, "page.js"), "datasetIndex") or {}
        on = [r for r in runs if r.get("dataset") == name and not r.get("changed")]
        latest = max(on, key=lambda r: (r.get("updated") or 0, r["slug"]))["slug"] if on else None
        datasets[name] = {"paths": index.get("paths") or [], "run": latest}
    shown = [r for r in runs if not r.get("changed")]
    home = max(shown, key=lambda r: (r.get("updated") or 0, r["slug"]))["slug"] if shown else None
    os.makedirs(os.path.join(root, "runs"), exist_ok=True)
    path = os.path.join(root, "runs", "index.js")
    _atomic(path, _call("index", {"runs": runs, "datasets": datasets, "home": home}))
    return path


def _remove_old_pages(root: str) -> None:
    """The layout before: a page per run, and the runs index that opened the last of them (only files ours)."""
    top = os.path.join(root, "runs")
    for old in [os.path.join(top, "index.html")] + [
        os.path.join(top, d, "index.html") for d in (os.listdir(top) if os.path.isdir(top) else [])
    ]:
        if os.path.isfile(old) and _ours(old):
            os.remove(old)


def update_run(out: str) -> str:
    """What a run in a workspace writes as it goes: its experiments as files, its own runs/<slug>/page.js and
    runs/index.js; the shell if it is missing or out of date, and its dataset's page.js if it is missing. Nothing
    of another run's. Returns the shell's path.
    """
    out = os.path.abspath(out)
    root = workspace_of(out)
    shell = write_shell(root)
    write_experiments(out)
    folder = dataset_of(out)[1]
    if folder:
        write_dataset_page(folder, root, only_if_missing=True)
    write_run_page(out, root)
    write_runs_index(root)
    _remove_old_pages(root)
    return shell


def write_dataset(dataset: str) -> str:
    """What building a dataset writes: its data/<name>/page.js, the shell if needed, and runs/index.js (the dataset
    in the tree). Returns the shell's path.
    """
    dataset = os.path.abspath(dataset)
    root = os.path.dirname(os.path.dirname(dataset))
    shell = write_shell(root)
    write_dataset_page(dataset, root)
    write_runs_index(root)
    return shell


def write_workspace(root: str, run: str | None = None) -> str:
    """The whole workspace's page: the shell, each dataset's page.js (where it has changed), each run's page.js
    (a run's experiments written as files first when it has none yet or its report is newer) and runs/index.js.
    Returns the shell's path.
    """
    root = os.path.abspath(root)
    shell = write_shell(root)
    data_dir = os.path.join(root, "data")
    for name in sorted(os.listdir(data_dir)) if os.path.isdir(data_dir) else []:
        if is_dataset(os.path.join(data_dir, name)):
            write_dataset_page(os.path.join(data_dir, name), root)
    for out in _runs_in(root):
        report = os.path.join(out, "report", "data.js")
        settings = os.path.join(out, "settings.json")
        if os.path.isfile(report) and (
            (run and os.path.abspath(run) == out)
            or not os.path.isdir(os.path.join(out, "experiments"))
            or not os.path.isfile(settings)
            or os.path.getmtime(report) > os.path.getmtime(settings)
        ):
            write_experiments(out)
        write_run_page(out, root)
    write_runs_index(root)
    _remove_old_pages(root)
    return shell


def write(out: str) -> str:
    """The page over the run in OUT: the workspace's page when OUT is WORKSPACE/runs/<slug>; else OUT's own."""
    if workspace_of(out):
        return update_run(out)
    if os.path.exists(os.path.join(out, "report", "data.js")):
        given(out)  # before anything is written
    run = write_experiments(out)
    dirs = layout(out)
    meta = _json(os.path.join(dirs["context"], "metadata.json"), {}) or {}
    title = (run or {}).get("name") or meta.get("name") or os.path.basename(out)
    name, slug = dataset_of(out)[0], slug_of(out)
    own, ds_files = run_files(out, out), dataset_files(dirs, dataset_of(out)[0], out)
    try:
        write_runs(out)
    except (OSError, ValueError) as e:  # the runs' index is a convenience: never the page's failure
        print(f"warning: the runs index beside {out} was not written ({e})", file=sys.stderr)
    entry, card = _dataset_entry(dirs, name, ds_files)
    entry["run"] = slug
    runs = []
    for r in runs_of(out):  # the folder's runs: this one shown, each other one a page of its own
        runs.append(
            _run_entry(out, own, name) | {"has": r["has"]}
            if r["slug"] == slug
            else r | {"href": True}
        )
    if not any(r["slug"] == slug for r in runs):
        runs.append(_run_entry(out, own, name) | {"has": []})
    data = {
        "title": title,
        "status": (run or {}).get("status") or "",
        "workspace": False,
        "home": slug,
        "files": [{"path": "runs", "kind": "runs"}] + own + ds_files,
        "datasets": {name: entry},
        "runs": runs,
        "libs": libs(out),
    }
    return _render(out, data, title, {name: card} if card else {})


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m autodiscovery.context.page WORKSPACE | OUT")
    target = sys.argv[1]
    print(
        write_workspace(target)
        if os.path.isdir(os.path.join(target, "runs"))
        and os.path.isdir(os.path.join(target, "data"))
        else write(target)
    )
