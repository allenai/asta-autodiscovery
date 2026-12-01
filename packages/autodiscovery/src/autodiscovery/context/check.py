"""Check a built dataset against the raw OCR records and what was withheld.

    python -m autodiscovery.context.check WORKSPACE/data/<name>

It imports nothing from the build: it reads the dataset's context/ and source/ (what a run is given) as an agent
would, its withheld/ (the documents, their OCR records, the verbatim evidence, the papers' text and the removed
sentences), and the claims in its .context/build.json (what the audit read and found, the titles and the
description's dropped sentences), and fails unless:

  types         metadata.json has the fields AutoDS reads; context/evidence.json and withheld/evidence.json are
                theorizer TheoryStores of one ExtractionSchema and ExtractionResults whose records have the
                schema's slots, of their types; withheld/papers.json is a PaperStoreFile; withheld/results.json is
                a list of EvidenceRefs with the build's own keys (id, sentence, stage, marker, char_start,
                char_end). When asta-schema is installed, each also validates as its asta-schema type
                (DatasetMetadata, TheoryStore, PaperStoreFile, EvidenceRef). The other checks run only once this
                passes
  evidence      every record is in both evidence files, once, under the same uuid, document, kind, topic and
                page; its verbatim text is its OCR block word for word, on the block's page, at its char_start
                and char_end in its paper's text, with a box inside the page; its masked text is the verbatim
                text with exactly the results.json sentences of that record masked (a run of them side by side
                as one mark); its heading in context/ is its verbatim heading or none
  withheld      each removed sentence of results.json is in its record's verbatim text at its offsets, names the
                mark that replaced it, gives a reason, and is nowhere in context/ (one of 25 characters or fewer:
                not in its record); every uuid it names is a record; no sentence dropped from the description (over
                25 characters) nor a document's title (one of 30 or fewer, a project's name, aside) is in context/
  audit         the build's audit read evidence.json and metadata.json as they are now, found every passage it
                quoted, and its last reading quoted nothing it had not already removed
  citations     each sentence of the description's summary (metadata.json's) cites records by id, [E12] or
                [E3, E25], each the uuid of a record of context/evidence.json with text left; its All snippets
                section holds exactly the records of context/evidence.json, each once, as masked
  files         each dataset of metadata.json is a file in source/; the dataset holds only context/, source/,
                withheld/ and .context/ (and page.js, its part of the workspace page); context/ only README.md, metadata.json and evidence.json; source/ is
                what came in, byte for byte (the files .context/inputs.json lists for it, with their hashes), and
                no PDF or OCR record; context/ and source/ hold no link and no copy of a withheld file (so nothing
                in withheld/ is reachable from what a run is given); withheld/ holds only the documents, their OCR
                records, evidence.json, papers.json and results.json

A dataset built before evidence.json (context/snippets.json) is checked by check_snippets.py, as it was then.
"""

from __future__ import annotations

import gzip
import json
import os
import re
import sys

from .check_snippets import PAGE, finish, read, runs, same, sha256, strings, tokens, ws

MARK = "[removed: result statement]"
CITE = r"E\d+"
ALL = "All snippets"
TOPICS = {
    "provenance",
    "units_and_linkage",
    "sampling_design",
    "measurement",
    "codebook",
    "missingness",
    "dependence",
    "limitations",
    "analysis_precedents",
}
CONTEXT_SLOTS = {"text": str, "kind": str, "topic": str, "page": int, "section": (str, type(None))}
WITHHELD_SLOTS = {
    **CONTEXT_SLOTS,
    "char_start": int,
    "char_end": int,
    "ocr_block": str,
    "boxes": list,
}
OWN = {"id": str, "sentence": str, "stage": str, "marker": int, "char_start": int, "char_end": int}
WITHHELD_FILES = ("evidence.json", "papers.json", "results.json")


def records(store: dict) -> list[tuple[str, dict]]:
    """(paper_id, record) for every record of a TheoryStore's extraction results, in order."""
    return [
        (res.get("paper_id"), r)
        for res in store["extraction_results"].values()
        for r in res["extracted_data"]
    ]


def check_types(meta, stores: dict, papers, results) -> list:
    """Each file has the shape the context relies on, of its types; with asta-schema installed, it validates
    as its asta-schema type too.
    """
    fails = []

    def need(where, ok, what):
        if not ok:
            fails.append((where, what))

    def text(x):
        return isinstance(x, str)

    meta = meta if isinstance(meta, dict) else {}
    need("metadata.json", text(meta.get("description")), "has no description")
    datasets = meta.get("datasets")
    need("metadata.json", isinstance(datasets, list), "has no list of datasets")
    for i, d in enumerate(datasets if isinstance(datasets, list) else []):
        d = d if isinstance(d, dict) else {}
        raw = (d.get("columns") if isinstance(d.get("columns"), dict) else {}).get("raw")
        need(f"metadata.json datasets[{i}]", text(d.get("name")), "has no name")
        need(f"metadata.json datasets[{i}]", text(d.get("description")), "has no description")
        if (
            "columns" in d
        ):  # AutoDS's builder gives a .csv or .tsv its columns, and nothing else any
            need(
                f"metadata.json datasets[{i}]",
                isinstance(raw, list)
                and all(
                    isinstance(c, dict) and text(c.get("name")) and text(c.get("description"))
                    for c in raw
                ),
                "columns.raw is not a list of {name, description}",
            )
    for f, (store, slots) in stores.items():
        store = store if isinstance(store, dict) else {}
        schemas = store.get("extraction_schemas")
        results_ = store.get("extraction_results")
        need(f, isinstance(schemas, dict) and len(schemas) == 1, "has not one extraction schema")
        need(f, isinstance(results_, dict) and results_, "has no extraction results")
        need(f, not store.get("theories"), "holds theories")
        if not (isinstance(schemas, dict) and isinstance(results_, dict)):
            continue
        (sid, schema), *_ = schemas.items() or [(None, {})]
        names = [s.get("name") for s in (schema or {}).get("schema") or [] if isinstance(s, dict)]
        need(f, sorted(names) == sorted(slots), f"its schema's slots are not {sorted(slots)}")
        for rk, res in results_.items():
            res = res if isinstance(res, dict) else {}
            need(f"{f} {rk}", text(res.get("paper_id")), "names no paper")
            need(f"{f} {rk}", res.get("extraction_schema_id") == sid, "is not of its schema")
            data = res.get("extracted_data")
            need(f"{f} {rk}", isinstance(data, list), "has no extracted_data")
            for i, r in enumerate(data if isinstance(data, list) else []):
                where = f"{f} {rk}[{i}]"
                r = r if isinstance(r, dict) else {}
                need(
                    where,
                    text(r.get("uuid")) and re.fullmatch(CITE, r["uuid"]),
                    "uuid is not E<n>",
                )
                need(where, set(r) == {"uuid", *slots}, f"keys are not uuid and {sorted(slots)}")
                for k, t in slots.items():
                    need(
                        where,
                        isinstance(r.get(k), t) and type(r.get(k)) is not bool,
                        f"{k} is no {t}",
                    )
                need(where, text(r.get("text")) and r["text"].strip(), "text is empty")
                need(where, r.get("kind") in ("body", "table"), "kind is not body or table")
                need(where, r.get("topic") in TOPICS, "topic is not a known topic")
                if "boxes" in slots:
                    need(
                        where,
                        isinstance(r.get("boxes"), list)
                        and all(text(b) and len(b.split()) == 4 for b in r["boxes"]),
                        'boxes are not "x0 y0 x1 y1"',
                    )
    papers = papers if isinstance(papers, dict) else {}
    store = papers.get("paperstore")
    need("withheld/papers.json", isinstance(store, dict) and store, "has no paperstore")
    for k, p in (store if isinstance(store, dict) else {}).items():
        p = p if isinstance(p, dict) else {}
        need(f"withheld/papers.json {k}", text(p.get("paper_markdown")), "has no paper_markdown")
    need("withheld/results.json", isinstance(results, list), "is not a list")
    for i, r in enumerate(results if isinstance(results, list) else []):
        where = f"withheld/results.json[{i}]"
        r = r if isinstance(r, dict) else {}
        need(where, text(r.get("text")) and r["text"].strip(), "gives no reason (text)")
        need(
            where,
            isinstance(r.get("uuids"), list) and len(r["uuids"]) == 1 and text(r["uuids"][0]),
            "uuids is not one record's uuid",
        )
        for k, t in OWN.items():
            need(where, type(r.get(k)) is t, f"{k} is no {t.__name__}")
        need(where, text(r.get("id")) and re.fullmatch(r"R\d+", r["id"]), "id is not R<n>")
    try:
        from asta_schema.auto_discovery.files import DatasetMetadata
        from asta_schema.theorizer import EvidenceRef, PaperStoreFile, TheoryStore
        from pydantic import TypeAdapter
    except ImportError:
        return fails
    for model, name, raw in (
        (DatasetMetadata, "metadata.json", meta),
        *((TheoryStore, f, v) for f, (v, _) in stores.items()),
        (PaperStoreFile, "withheld/papers.json", papers),
        (TypeAdapter(list[EvidenceRef]), "withheld/results.json", results),
    ):
        try:
            (model.validate_python if isinstance(model, TypeAdapter) else model.model_validate)(raw)
        except Exception as e:
            fails.append((name, str(e)[:300]))
    return fails


def mask(text: str, spans: list[tuple[int, int]]) -> tuple[str, list[int]]:
    """`text` with each span replaced by the mark, spans with only whitespace between them as one; and which
    mark each span is (in the order given).
    """
    order = sorted(range(len(spans)), key=lambda i: spans[i])
    runs_: list[list] = []  # [start, end, [span indexes]]
    for i in order:
        a, b = spans[i]
        if runs_ and not text[runs_[-1][1] : a].strip() and a >= runs_[-1][1]:
            runs_[-1][1] = max(runs_[-1][1], b)
            runs_[-1][2].append(i)
        else:
            runs_.append([a, b, [i]])
    which = [0] * len(spans)
    for k, (_, _, idx) in enumerate(runs_):
        for i in idx:
            which[i] = k
    out = text
    for a, b, _ in reversed(runs_):
        out = out[:a] + MARK + out[b:]
    return out, which


def all_snippets(description: str) -> list[tuple[str, str]] | None:
    """(uuid, text) of each entry of the description's All snippets section, in order; None without one."""
    head = f"\n## {ALL}\n"
    if head not in description:
        return None
    body = description.split(head, 1)[1]
    return [
        (m.group(1), m.group(2).rstrip("\n"))
        for m in re.finditer(
            r"(?ms)^\[(" + CITE + r")\][ \n](.*?)(?=\n\n(?:\[" + CITE + r"\][ \n]|### )|\Z)", body
        )
    ]


def main(root: str) -> bool:
    """Check the dataset at `root` (WORKSPACE/data/<name>); write .context/check.json and say whether all passed."""
    state_dir, ctx = os.path.join(root, ".context"), os.path.join(root, "context")
    wdir = os.path.join(root, "withheld")
    if not os.path.exists(os.path.join(ctx, "evidence.json")) and os.path.exists(
        os.path.join(ctx, "snippets.json")
    ):
        from . import check_snippets

        return check_snippets.main(root)
    state = json.loads(read(os.path.join(state_dir, "build.json")))
    meta = json.loads(read(os.path.join(ctx, "metadata.json")))

    def load(path):
        return json.loads(read(path)) if os.path.exists(path) else {}

    masked_store = load(os.path.join(ctx, "evidence.json"))
    verbatim_store = load(os.path.join(wdir, "evidence.json"))
    papers = load(os.path.join(wdir, "papers.json"))
    results = load(os.path.join(wdir, "results.json"))
    result = {
        "types": check_types(
            meta,
            {
                "context/evidence.json": (masked_store, CONTEXT_SLOTS),
                "withheld/evidence.json": (verbatim_store, WITHHELD_SLOTS),
            },
            papers,
            results if os.path.exists(os.path.join(wdir, "results.json")) else None,
        )
    }
    if result["types"]:  # the other checks read the fields it found missing
        return finish(state_dir, result, {})

    # the raw OCR blocks, by document and (page, the recogniser's block number), and the page sizes
    blocks, n_docs = {}, {}
    for i, (doc, d) in enumerate(sorted(state["documents"].items()), 1):
        n_docs[str(i)] = doc
        with gzip.open(os.path.join(wdir, d["ocr"]), "rt") as f:
            rec = json.load(f)
        if rec["sha1"] != d["sha1"]:
            raise SystemExit(f"{d['ocr']} is not the OCR record of {doc}")
        for n, page in enumerate(rec["pages"], 1):
            for b in page.get("res", page)["parsing_res_list"]:
                blocks[(doc, n, int(b["block_id"]))] = b

    # evidence: both files, record by record
    fails = []
    shown = {}  # uuid -> (paper, record), as context/ has it
    for paper, r in records(masked_store):
        if r["uuid"] in shown:
            fails.append((r["uuid"], "is in context/evidence.json twice"))
        shown[r["uuid"]] = (paper, r)
    held = {}
    for paper, r in records(verbatim_store):
        if r["uuid"] in held:
            fails.append((r["uuid"], "is in withheld/evidence.json twice"))
        held[r["uuid"]] = (paper, r)
    fails += [(u, "is in context/evidence.json only") for u in sorted(set(shown) - set(held))]
    fails += [(u, "is in withheld/evidence.json only") for u in sorted(set(held) - set(shown))]
    texts = {
        k: (p.get("paper_markdown") or "") for k, p in (papers.get("paperstore") or {}).items()
    }
    by_uuid: dict[str, list[dict]] = {}
    for r in results:
        by_uuid.setdefault(r["uuids"][0], []).append(r)
    for uuid in sorted(set(shown) & set(held), key=lambda u: int(u[1:])):
        (paper, m), (hpaper, v) = shown[uuid], held[uuid]
        if paper != hpaper or any(m[k] != v[k] for k in ("kind", "topic", "page")):
            fails.append((uuid, "differs between the two evidence files"))
        if m["section"] not in (None, v["section"]):
            fails.append((uuid, "its heading in context/ is not its own"))
        if paper not in texts:
            fails.append((uuid, f"its paper {paper} is not in papers.json"))
        elif texts[paper][v["char_start"] : v["char_end"]] != v["text"]:
            fails.append((uuid, "is not at its char_start and char_end in its paper's text"))
        di, _, rest = v["ocr_block"].partition("-")
        page, _, k = rest.partition("-")
        block = (
            blocks.get((n_docs.get(di), int(page), int(k)))
            if page.isdigit() and k.isdigit()
            else None
        )
        if block is None or n_docs.get(di) != paper or int(page) != v["page"]:
            fails.append((uuid, "names no OCR block of its paper and page"))
        elif not same(block, v["text"]):
            fails.append((uuid, "its verbatim text is not its OCR block word for word"))
        try:
            box = [float(x) for x in v["boxes"][0].split()]
        except (IndexError, ValueError):
            box = []
        if (
            len(box) != 4
            or not all(0 <= x <= 1 for x in box)
            or box[0] >= box[2]
            or box[1] >= box[3]
        ):
            fails.append((uuid, "no box inside the page"))
        own = by_uuid.get(uuid, [])
        want, which = mask(v["text"], [(r["char_start"], r["char_end"]) for r in own])
        if m["text"] != want:
            fails.append(
                (uuid, "its masked text is not its verbatim text with its removed sentences masked")
            )
        for r, k in zip(own, which, strict=True):
            if r["marker"] != k:
                fails.append(
                    (r["id"], f"names mark {r['marker']} of {uuid}, not the one it replaced")
                )
    result["evidence"] = fails

    # withheld: what agents can read is every text file of context/, JSON strings decoded
    readable = []
    for r_, _, fs in os.walk(ctx):
        for f in fs:
            if not f.endswith((".json", ".md", ".txt", ".csv")):
                continue
            body = read(os.path.join(r_, f))
            readable.append(ws(body))
            if f.endswith(".json"):
                readable += [ws(s) for s in strings(json.loads(body))]
    agent_text = "\n".join(readable)
    fails = []
    ids = [r["id"] for r in results]
    fails += [(i, "is in results.json twice") for i in sorted({i for i in ids if ids.count(i) > 1})]
    for r in results:
        rid, uuid, s = r["id"], r["uuids"][0], ws(r["sentence"])
        if uuid not in held:
            fails.append((rid, f"names {uuid}, which is no record"))
            continue
        verbatim = held[uuid][1]["text"]
        if verbatim[r["char_start"] : r["char_end"]] != r["sentence"]:
            fails.append((rid, "is not at its offsets in its record's verbatim text"))
        if len(s) > 25 and s in agent_text:
            fails.append((rid, "removed, yet in what agents read"))
        elif (  # a short one is common words: it need only be gone from its record
            len(s) <= 25
            and tokens(s)
            and uuid in shown
            and runs(shown[uuid][1]["text"], s) >= runs(verbatim, s)
        ):
            fails.append((rid, "removed, yet still in its record"))
    for d in (state["summary"].get("description") or {}).get("removed") or []:
        s = ws(d["text"])
        if len(s) > 25 and s in agent_text:
            fails.append(
                (d["sentence"], "a sentence dropped from the description, yet in what agents read")
            )
    for h in (state["summary"].get("headings") or {}).get("removed") or []:
        if any(r["section"] == h["text"] for _, r in shown.values()):
            fails.append((h["text"][:60], "a heading left out, yet shown in context/evidence.json"))
    for doc, title in (state["dataset"].get("titles") or {}).items():
        # a short title (a project's name) is how the documents refer to the study throughout
        if len(title) > 30 and ws(title).lower() in agent_text.lower():
            fails.append((doc, "its title is in what agents read"))
    result["withheld"] = fails

    # audit: it read what agents read now, found every passage it quoted, and its last reading quoted nothing new
    done = state.get("audit") or {}
    now = {rel: sha256(os.path.join(ctx, rel)) for rel in ("evidence.json", "metadata.json")}
    fails = []
    if not done or not done.get("rounds"):
        fails.append(("audit", "the build has no audit"))
    else:
        if done.get("read") != now:
            fails.append(("audit", "it did not read context/ as it is now"))
        if done["rounds"][-1].get("removed"):
            fails.append(
                ("audit", "its last reading removed sentences, and nothing read them again")
            )
    fails += [
        (
            f.get("where") or "?",
            f"the audit ({done.get('model')}) quotes a result not found in what it read: "
            f"{ws(f.get('quote') or '')[:150]}",
        )
        for f in done.get("unlocated") or []
    ]
    result["audit"] = fails

    # citations: the summary cites records with text left; All snippets is every record, once, as masked
    description = meta.get("description", "")
    summary = description.split(f"\n## {ALL}\n", 1)[0]
    with_text = {u for u, (_, r) in shown.items() if re.search(r"\w", r["text"].replace(MARK, ""))}
    fails, n_sentences = [], 0
    for part in re.split(r"(?m)^## ", summary)[1:]:
        head, _, body = part.partition("\n")
        if head.strip() == "Sources":
            continue
        for sent in re.split(
            r"(?<=\])\s+(?=\S)", ws(body)
        ):  # each sentence ends with its citations
            if not sent:
                continue
            n_sentences += 1
            cited = [
                c.strip()
                for g in re.findall(r"\[(" + CITE + r"(?:,\s*" + CITE + r")*)\]", sent)
                for c in g.split(",")
            ]
            if not cited:
                fails.append((sent[:80], "cites nothing"))
            for c in cited:
                if c not in with_text:
                    fails.append((sent[:80], f"cites {c}, which is no record with text left"))
    entries = all_snippets(description)
    if entries is None:
        fails.append((ALL, "the description has no All snippets section"))
    else:
        got = [u for u, _ in entries]
        fails += [
            (u, f"is in {ALL} more than once") for u in sorted({u for u in got if got.count(u) > 1})
        ]
        fails += [
            (u, f"is not in {ALL}") for u in sorted(set(shown) - set(got), key=lambda u: int(u[1:]))
        ]
        fails += [(u, f"is in {ALL}, but is no record") for u in sorted(set(got) - set(shown))]
        for u, t in entries:
            if u in shown and t != shown[u][1]["text"]:
                fails.append((u, f"is not in {ALL} as it is masked in context/evidence.json"))
    result["citations"] = fails

    # files
    allowed = {"README.md", "metadata.json", "evidence.json"}
    fails = []
    for d in meta.get("datasets", []):
        path = os.path.normpath(os.path.join(ctx, d["name"]))
        source = os.path.join(root, "source")
        if os.path.commonpath([path, source]) != source or not os.path.isfile(path):
            fails.append((d["name"], "a dataset of metadata.json that is not a file in source/"))
    ipath = os.path.join(state_dir, "inputs.json")
    came = json.loads(read(ipath))["files"] if os.path.exists(ipath) else {}
    came = {k: v for k, v in came.items() if k.startswith("source/")}
    there = {}
    for r_, ds, fs in os.walk(os.path.join(root, "source")):
        ds[:] = [d for d in ds if d != "__pycache__"]  # written by a run that imported its code
        for f in fs:
            full = os.path.join(r_, f)
            there[os.path.relpath(full, root)] = sha256(full)
            if f.lower().endswith((".pdf", ".json.gz")):
                fails.append((os.path.relpath(full, root), "a document or OCR record in source/"))
    fails += [
        (
            rel,
            "in source/, but not what came in" if rel not in came else "differs from what came in",
        )
        for rel in sorted(there)
        if there[rel] != came.get(rel)
    ]
    fails += [(rel, "came in, but is not in source/") for rel in sorted(set(came) - set(there))]
    kept = {*WITHHELD_FILES, *state["documents"], *(d["ocr"] for d in state["documents"].values())}
    for r_, ds, fs in os.walk(wdir):
        for f in (*fs, *ds):
            rel = os.path.relpath(os.path.join(r_, f), wdir)
            if rel not in kept or os.path.islink(os.path.join(r_, f)):
                fails.append(
                    (
                        f"withheld/{rel}",
                        "is not a document, its OCR record or a file of the build's",
                    )
                )
    fails += [
        (f, "is not context/, source/, withheld/, .context/ or its page")
        for f in sorted(os.listdir(root))
        if not (
            f in ("context", "source", "withheld", ".context")
            and os.path.isdir(os.path.join(root, f))
            or f == PAGE  # the workspace page's part for this dataset, written by the page
            and os.path.isfile(os.path.join(root, f))
            and not os.path.islink(os.path.join(root, f))
        )
    ]
    held_files = {
        sha256(os.path.join(r_, f))
        for r_, _, fs in os.walk(wdir)
        for f in fs
        if not os.path.islink(os.path.join(r_, f))
    }
    for top in ("context", "source"):
        for r_, ds, fs in os.walk(os.path.join(root, top)):
            for f in (*fs, *ds):
                full = os.path.join(r_, f)
                rel = os.path.relpath(full, root)
                if os.path.islink(full):
                    fails.append((rel, "is a link"))
                elif f in fs and sha256(full) in held_files:
                    fails.append((rel, "is a copy of a file in withheld/"))
                elif f in fs and top == "context" and os.path.relpath(full, ctx) not in allowed:
                    fails.append((rel, "is not part of a context"))
    result["files"] = fails

    counts = {
        "records": len(shown),
        "removed": len(results),
        "description_sentences": n_sentences,
    }
    return finish(state_dir, result, counts)


if __name__ == "__main__":
    sys.exit(0 if main(os.path.abspath(sys.argv[1])) else 3)
