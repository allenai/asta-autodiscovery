"""Check a dataset built before evidence.json, in the layout of then: context/snippets.json (Semantic Scholar's
snippet-search shape) and withheld/results.json of the same shape. A run can still be given such a dataset
(with no --input); check.py hands it here.

It imports nothing from the build: it reads the dataset's context/ and source/ (what a run is given) as an agent
would, its withheld/ (the documents, their OCR records and results.json), and the claims in its
.context/build.json (which OCR block each snippet is, which sentences were removed, what the audit read and
found), and fails unless:

  types         metadata.json, each snippet file and withheld/results.json have the shape AutoDS and the snippet
                search give them (each field the context relies on, of its type; an item of results.json is a
                removed sentence, R<n>, and also says where it came from, why and by which stage), and validate
                against asta-schema's DatasetMetadata and SnippetMatch too when asta-schema is installed; the other
                checks run only once this passes
  snippets      each snippet is its OCR block word for word (tables cell by cell), apart from removed sentences,
                on the block's page, with a box inside the page; a snippet a sentence was removed from shows the
                mark; each block the build picked is in context/snippets/, or has no text left and so is not
  withheld      each removed sentence of results.json is the build's, is in the block it came from (for a text
                block, at its offsets), names a mark of its snippet that is there, and is nowhere in context/ (one
                of 25 characters or fewer: not in its snippet); no sentence dropped from the description (over 25
                characters) nor a document's title (one of 30 or fewer, a project's name, aside) is in context/
  audit         the build's audit read snippets.json and metadata.json as they are now, found every passage it
                quoted, and its last reading quoted nothing it had not already removed
  citations     each sentence of the description (metadata.json's) cites snippets by id, [E12] or [E3, E25], each
                an id of snippets.json; no id is in it twice
  files         each dataset of metadata.json is a file in source/; the dataset holds only context/, source/,
                withheld/ and .context/; context/ only README.md, metadata.json and snippets.json; source/ is
                what came in, byte for byte (the files .context/inputs.json lists for it, with their hashes), and
                no PDF or OCR record; context/ and source/ hold no link and no copy of a withheld file (so nothing
                in withheld/ is reachable from what a run is given); withheld/ holds only the documents, their OCR
                records and results.json
"""

from __future__ import annotations

import collections
import gzip
import hashlib
import html
import json
import os
import re
import sys

FURNITURE = {"header", "footer", "number", "header_image", "footer_image"}
MARK = "[removed: result statement]"
PAGE = "page.js"  # beside context/: the dataset's part of the workspace page, which the page writes
CITE = r"E\d+"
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


def read(path: str) -> str:
    with open(path, errors="replace") as f:
        return f.read()


def ws(s) -> str:
    return " ".join(str(s).split())


def tokens(s: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9]+", html.unescape(re.sub(r"</?[A-Za-z][^<>]*>", " ", s)))


def runs(text: str, piece: str) -> int:
    """How many times `piece`'s words run, whole, in `text` (a table's tags and pipes aside)."""
    return f" {' '.join(tokens(text))} ".count(f" {' '.join(tokens(piece))} ")


def contains(block: dict, piece: str) -> bool:
    """Whether the OCR block holds `piece`: as text, or for a table (which the context shows as Markdown) as
    the same run of cell words.
    """
    content = block.get("block_content") or ""
    if block["block_label"] == "table":
        return " ".join(tokens(piece)) in " ".join(tokens(content))
    return ws(piece) in ws(content)


def same(block: dict, text: str) -> bool:
    """Whether `text` is the OCR block word for word: its text, or for a table (which the context shows as
    Markdown) the same run of cell words.
    """
    content = block.get("block_content") or ""
    if block["block_label"] == "table":
        return tokens(text) == tokens(content)
    return ws(text) == ws(content)


def sha256(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def strings(x):
    """Every string in a JSON value."""
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from strings(v)
    elif isinstance(x, list):
        for v in x:
            yield from strings(v)


def check_types(meta, snippet_files: dict, removed: tuple[str, ...] = ()) -> list:
    """Each field of metadata.json and of the snippet files that the context relies on, of its type. The items of
    the files named in `removed` are removed sentences (R<n>), which also say where they came from, why and by
    which stage.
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
    for f, raw in snippet_files.items():
        raw = raw if isinstance(raw, dict) else {}
        need(f, text(raw.get("retrievalVersion")), "has no retrievalVersion")
        need(f, isinstance(raw.get("data"), list), "has no list of data")
        for i, item in enumerate(raw.get("data") if isinstance(raw.get("data"), list) else []):
            item = item if isinstance(item, dict) else {}
            snip = item.get("snippet") if isinstance(item.get("snippet"), dict) else {}
            where = f"{f} data[{i}]"
            need(where, text(snip.get("text")) and snip["text"].strip(), "snippet.text is empty")
            need(where, text(snip.get("snippetKind")), "has no snippet.snippetKind")
            kind = "R" if f in removed else "E"
            need(
                where,
                text(item.get("id")) and re.fullmatch(kind + r"\d+", item["id"]),
                f"id is not {kind}<n>",
            )
            need(where, item.get("topic") in TOPICS, "topic is not a known topic")
            need(where, type(item.get("page")) is int, "page is not a whole number")
            own = ()
            if f in removed:
                own = ("from", "marker", "blockOffset", "why", "stage")
                off = item.get("blockOffset") if isinstance(item.get("blockOffset"), dict) else {}
                need(
                    where,
                    text(item.get("from")) and re.fullmatch(r"E\d+", item["from"]),
                    "from is not E<n>",
                )
                need(
                    where,
                    item.get("marker") is None or type(item.get("marker")) is int,
                    "marker is not a whole number or null",
                )
                need(
                    where,
                    type(off.get("start")) is int
                    and type(off.get("end")) is int
                    and off["start"] <= off["end"],
                    "blockOffset is not {start, end}",
                )
                need(where, text(item.get("why")) and item["why"].strip(), "says no why")
                need(where, text(item.get("stage")) and item["stage"].strip(), "says no stage")
            extra = set(item) - {"snippet", "id", "topic", "page", *own}
            need(where, not extra, f"has keys a snippet has not: {sorted(extra)}")
    try:
        from asta_schema.auto_discovery.files import DatasetMetadata
        from asta_schema.s2 import SnippetMatch
    except ImportError:
        return fails
    for model, name, raw in (
        (DatasetMetadata, "metadata.json", meta),
        *((SnippetMatch, f, v) for f, v in snippet_files.items()),
    ):
        try:
            model.model_validate(raw)
        except Exception as e:
            fails.append((name, str(e)[:300]))
    return fails


def main(root: str) -> bool:
    """Check the dataset at `root` (WORKSPACE/data/<name>); write .context/check.json and say whether all passed."""
    state_dir, ctx = os.path.join(root, ".context"), os.path.join(root, "context")
    state = json.loads(read(os.path.join(state_dir, "build.json")))
    meta = json.loads(read(os.path.join(ctx, "metadata.json")))
    spath = os.path.join(ctx, "snippets.json")
    snippet_files = {"snippets.json": json.loads(read(spath)) if os.path.exists(spath) else {}}
    wdir = os.path.join(root, "withheld")
    wpath = os.path.join(wdir, "results.json")
    removed = json.loads(read(wpath)) if os.path.exists(wpath) else {}
    result = {
        "types": check_types(
            meta, {**snippet_files, "withheld/results.json": removed}, ("withheld/results.json",)
        )
    }
    if result["types"]:  # the other checks read the fields it found missing
        return finish(state_dir, result, {})

    # the raw OCR blocks, by document and (page, the recogniser's block number)
    blocks = {}
    for doc, d in state["documents"].items():
        with gzip.open(os.path.join(wdir, d["ocr"]), "rt") as f:
            rec = json.load(f)
        if rec["sha1"] != d["sha1"]:
            raise SystemExit(f"{d['ocr']} is not the OCR record of {doc}")
        for n, page in enumerate(rec["pages"], 1):
            for b in page.get("res", page)["parsing_res_list"]:
                blocks[(doc, n, int(b["block_id"]))] = b

    # snippets
    fails, seen = [], {}
    by_from = collections.defaultdict(list)
    for r in removed["data"]:
        by_from[r["from"]].append(r)
    for fname, raw in snippet_files.items():
        for item in raw["data"]:
            sid, text = item["id"], item["snippet"]["text"]
            if sid in seen:
                fails.append((sid, f"is in {fname} and in {seen[sid]}"))
            seen[sid] = fname
            at = state["snippets"].get(sid)
            block = blocks.get((at["doc"], at["page"], at["k"])) if at else None
            if block is None:
                fails.append((sid, "no OCR block behind it"))
                continue
            pieces = [p for p in text.split(MARK) if p.strip()]
            if block["block_label"] in FURNITURE:
                fails.append((sid, "is page furniture"))
            if not pieces or not all(contains(block, p) for p in pieces):
                fails.append((sid, "is not its OCR block's words"))
            elif MARK not in text and not same(block, text):
                fails.append((sid, "differs from its OCR block though nothing was removed"))
            if by_from[sid] and MARK not in text:
                fails.append((sid, "a sentence was removed from it, but it shows no mark"))
            if item.get("page") != at["page"]:
                fails.append((sid, "its page is not its OCR block's"))
            box = at.get("box") or []
            if (
                len(box) != 4
                or not all(0 <= v <= 1 for v in box)
                or box[0] >= box[2]
                or box[1] >= box[3]
            ):
                fails.append((sid, "no box inside the page"))
    fails += [
        (sid, "picked by the build, but in no snippet file though it has text left")
        for sid in state["snippets"]
        if sid not in seen and not by_from[sid]
    ]
    result["snippets"] = fails

    # withheld: what agents can read is every text file of context/, JSON strings decoded
    readable = []
    for r, _, fs in os.walk(ctx):
        for f in fs:
            if not f.endswith((".json", ".md", ".txt", ".csv")):
                continue
            body = read(os.path.join(r, f))
            readable.append(ws(body))
            if f.endswith(".json"):
                readable += [ws(s) for s in strings(json.loads(body))]
    agent_text = "\n".join(readable)
    texts = {i["id"]: i["snippet"]["text"] for raw in snippet_files.values() for i in raw["data"]}
    claimed = {r["id"]: r for r in state.get("removed") or []}
    fails = []
    for r in removed["data"]:
        rid, s, sid = r["id"], ws(r["snippet"]["text"]), r["from"]
        at = state["snippets"].get(sid)
        block = blocks.get((at["doc"], at["page"], at["k"])) if at else None
        if rid not in claimed or ws(claimed[rid]["text"]) != s or claimed[rid]["snippet"] != sid:
            fails.append((rid, "not a sentence the build removed"))
        if block is None or not contains(block, r["snippet"]["text"]):
            fails.append((rid, "not in the OCR block it names"))
        elif block["block_label"] != "table":
            off = r["blockOffset"]
            if (block.get("block_content") or "").strip()[off["start"] : off["end"]] != r[
                "snippet"
            ]["text"]:
                fails.append((rid, "not at its offsets in the OCR block"))
        if sid in texts:
            if r["marker"] is None or not 0 <= r["marker"] < texts[sid].count(MARK):
                fails.append((rid, f"names no mark of {sid}"))
        elif r["marker"] is not None:
            fails.append((rid, f"names a mark of {sid}, which is not in context/"))
        if len(s) > 25 and s in agent_text:
            fails.append((rid, "removed, yet in what agents read"))
        elif (  # a short one is common words: it need only be gone from its snippet
            len(s) <= 25
            and block
            and tokens(s)
            and sid in texts
            and runs(texts[sid], s) >= runs(block["block_content"] or "", s)
        ):
            fails.append((rid, "removed, yet still in its snippet"))
    fails += [
        (rid, "removed by the build, but not in withheld/results.json")
        for rid in sorted(set(claimed) - {r["id"] for r in removed["data"]})
    ]
    for d in (state["summary"].get("description") or {}).get("removed") or []:
        s = ws(d["text"])
        if len(s) > 25 and s in agent_text:
            fails.append(
                (d["sentence"], "a sentence dropped from the description, yet in what agents read")
            )
    for doc, title in (state["dataset"].get("titles") or {}).items():
        # a short title (a project's name) is how the documents refer to the study throughout
        if len(title) > 30 and ws(title).lower() in agent_text.lower():
            fails.append((doc, "its title is in what agents read"))
    result["withheld"] = fails

    # audit: it read what agents read now, found every passage it quoted, and its last reading quoted nothing new
    done = state.get("audit") or {}
    now = {rel: sha256(os.path.join(ctx, rel)) for rel in ("snippets.json", "metadata.json")}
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

    # citations
    holds = {i["id"] for raw in snippet_files.values() for i in raw["data"]}
    fails, n_sentences = [], 0
    for part in re.split(r"(?m)^## ", meta.get("description", ""))[1:]:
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
                if c not in holds:
                    fails.append((sent[:80], f"cites {c}, which is not in snippets.json"))
    result["citations"] = fails

    # files
    allowed = {"README.md", "metadata.json", "snippets.json"}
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
    for r, ds, fs in os.walk(os.path.join(root, "source")):
        ds[:] = [d for d in ds if d != "__pycache__"]  # written by a run that imported its code
        for f in fs:
            full = os.path.join(r, f)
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
    kept = {"results.json", *state["documents"], *(d["ocr"] for d in state["documents"].values())}
    for r, ds, fs in os.walk(wdir):
        for f in (*fs, *ds):
            rel = os.path.relpath(os.path.join(r, f), wdir)
            if rel not in kept or os.path.islink(os.path.join(r, f)):
                fails.append(
                    (f"withheld/{rel}", "is not a document, its OCR record or results.json")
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
    held = {
        sha256(os.path.join(r, f))
        for r, _, fs in os.walk(wdir)
        for f in fs
        if not os.path.islink(os.path.join(r, f))
    }
    for top in ("context", "source"):
        for r, ds, fs in os.walk(os.path.join(root, top)):
            for f in (*fs, *ds):
                full = os.path.join(r, f)
                rel = os.path.relpath(full, root)
                if os.path.islink(full):
                    fails.append((rel, "is a link"))
                elif f in fs and sha256(full) in held:
                    fails.append((rel, "is a copy of a file in withheld/"))
                elif f in fs and top == "context" and os.path.relpath(full, ctx) not in allowed:
                    fails.append((rel, "is not part of a context"))
    result["files"] = fails

    counts = {
        "snippets": sum(len(raw["data"]) for raw in snippet_files.values()),
        "removed": len(removed["data"]),
        "description_sentences": n_sentences,
    }
    return finish(state_dir, result, counts)


def finish(state_dir: str, result: dict, counts: dict) -> bool:
    """Print what each check found, write it to check.json, and say whether all passed."""
    ok = all(not v for v in result.values())
    for name, v in result.items():
        print(f"check {name:13}" + ("ok" if not v else f"FAILED ({len(v)})"))
        for where, why in v[:10]:
            print(f"    {where}: {why}")
    print(
        "check: "
        + ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in counts.items())
        + (": all ok" if ok else ": FAILED")
    )
    # written only when it changes, and whole: runs that check the dataset at once leave it as it was
    text = json.dumps(
        {"ok": ok, "counts": counts, "failures": result}, indent=1, ensure_ascii=False
    )
    path = os.path.join(state_dir, "check.json")
    if not (os.path.exists(path) and read(path) == text):
        tmp = f"{path}.{os.getpid()}"
        with open(tmp, "w") as f:
            f.write(text)
        os.replace(tmp, path)
    return ok


if __name__ == "__main__":
    sys.exit(0 if main(os.path.abspath(sys.argv[1])) else 3)
