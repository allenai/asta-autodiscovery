"""Build a dataset: what a run's agents are given about the data, from the documents that describe it.

    WORKSPACE/data/<name>/    the dataset, built once and used by every run on it; a run is given context/ and
                              source/ (copies, side by side alone in a temporary directory, as its data library
                              dirs); never withheld/ or .context/
      context/                nothing in it states a result
        metadata.json         AutoDS dataset metadata, as AutoDS itself writes it for each data file (its path,
                              ../source/<path in source/>, and for a .csv or .tsv its column names), and the
                              description every agent reads, each sentence citing the records it rests on by
                              uuid: [E12]
        evidence.json         the passages, as the theorizer's TheoryStore (asta_schema.theorizer): one
                              ExtractionSchema (slots text, kind, topic, page, section) and one ExtractionResult per
                              document, each record an OCR block word for word with its uuid (E12), except that each
                              sentence stating a result is replaced by [removed: result statement] (a run of them
                              by one)
        README.md             what is here and beside it, how to cite, and to use paths relative to it
      source/                 the data as delivered, byte for byte: a folder given as --input under its own name,
                              its data and any code that came with it side by side as the project shipped them
      withheld/               what agents never get, and nothing else: the documents, their OCR records,
                              evidence.json (the same records verbatim, with where each is: char_start and char_end
                              in its paper's text, ocr_block, boxes), papers.json (a PaperStoreFile: each document's
                              title and OCR text by page) and results.json (one EvidenceRef per removed sentence:
                              the reason it reports a result, the record it came from, and its id, sentence, stage,
                              mark and offsets)
      .context/build.json     where each record sits in its document (and the heading above it), each sentence
                              removed, the description's sentences and headings dropped, the classifier's passes,
                              the audit's rounds, the cost; beside it the kept model replies, the spend, the check,
                              the inputs' hashes and the build's identity

Three agents do the reading (team.py), and none writes a passage. Code cuts every OCR block into sentences (a
table into rows), and the agents name them by number. The writer picks OCR blocks and gives each a topic. The
classifier reads each picked block alone, as numbered sentences with those already removed shown as the mark,
and names the sentences that state a result, each with the specific result it reports; each is replaced by the
mark, and a block left with no text is not read again (its record is the mark alone). It reads every block that
has text left again, a fresh reply each pass, until a whole pass names none; only the spend cap bounds the
passes (a build stopped there is never a pass). The classifier also reads each heading above a record alone, the
same way; one that states a result is left out of context/. The writer then writes the description from the
records, each sentence citing the records it rests on; one that cites nothing with text left is dropped, and the
classifier reads each sentence alone the same way. Last, the auditor, a model of another provider, reads every
record and the description as written and quotes any result still there: each sentence it quotes is removed the
same way (from the description, dropped; a heading, left out), and it reads everything again, until it quotes
none. A quote that cannot be found in what it read fails the build (the check reads the audit's verdict). The
description's headings are written by code.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
from concurrent.futures import ThreadPoolExecutor

from . import ocr
from .team import Audit, Description, Flags, Picks, Team, Verdict

TOPICS = {  # key the model answers with: what it means
    "provenance": "Where the data come from",
    "units_and_linkage": "What a row is and how records link",
    "sampling_design": "How the sample was drawn",
    "measurement": "How each variable was measured",
    "codebook": "Variables and codes",
    "missingness": "What is missing and why",
    "dependence": "Clustering and other dependence",
    "limitations": "Known limitations",
    "analysis_precedents": "How these data have been analysed",
}
FURNITURE = ocr.FURNITURE
HEADINGS = {"paragraph_title", "doc_title"}
SECTIONS = ("Where the data come from", "How they were collected", "Known gaps and cautions")
MARK = "[removed: result statement]"
# a sentence does not end after one of these, nor after a piece that is only a number ("1.", a list's)
ABBREVIATIONS = {"fig.", "al.", "no.", "p.", "pp.", "vs.", "e.g.", "i.e.", "cf.", "ca."}
QUOTABLE = HEADINGS | {
    "text",
    "table",
    "figure_title",
    "footnote",
    "vision_footnote",
    "abstract",
    "content",
    "algorithm",
    "aside_text",
}
CHUNK_CHARS = 30000  # passages per writer call
AUDIT_CHARS = 30000  # text per auditor call; a longer text is read in parts, every part
SCHEMA_ID = "extraction-schema-1"
# the slots of a record, as the theorizer's ExtractionSlot: (name, type, description)
SLOTS = [
    (
        "text",
        "str",
        "The passage: one OCR block of the document word for word (a table as Markdown), except that each "
        f"sentence (a table: row) that reports a result is replaced by {MARK}, a run of them by one",
    ),
    ("kind", "str", "body (a passage of text) or table"),
    (
        "topic",
        "str",
        "What the passage is about: " + "; ".join(f"{k} ({v.lower()})" for k, v in TOPICS.items()),
    ),
    ("page", "int", "The page of the document it is on, from 1"),
    ("section", "str", "The heading above it in the document, or null"),
]
WITHHELD_SLOTS = [
    (
        SLOTS[0][0],
        SLOTS[0][1],
        "The passage: one OCR block of the document word for word, nothing removed",
    ),
    *SLOTS[1:],
    (
        "char_start",
        "int",
        "Where the text starts in its paper's text (papers.json's paper_markdown)",
    ),
    ("char_end", "int", "Where the text ends in its paper's text"),
    (
        "ocr_block",
        "str",
        "The OCR block: <document number>-<page>-<the recogniser's block number on the page>",
    ),
    (
        "boxes",
        "list",
        'Where it is on its page: each box "x0 y0 x1 y1", page fractions from the top left',
    ),
]
DATA = (".db", ".sqlite", ".sqlite3", ".csv", ".tsv")  # the files metadata.json names as datasets

PICK_PROMPT = """Below are passages from the source documents of a dataset, as OCR read them, each under its [ID].

Pick the passages that say how the data were produced or are organised: study design and sampling, fieldwork
and schedules, interventions, eligibility, what was measured and how, units of observation and how records link,
variable definitions and codes, data processing, what is missing and why, clustering and dependence, known
limitations of the data, and how these data have been analysed (methods only). Do not pick passages that mainly
report results, nor introductions, background, acknowledgements or references. A passage that mixes method and
results is worth picking: its result sentences are removed. Prefer the most specific passage; skip repeats.

For each pick give its ID (without the brackets) and one topic.

Topics: {topics}.

PASSAGES
{passages}"""

REASON = """`why` is your reason, specific to that sentence: name the result it reports (the quantity, estimate,
comparison, trend, effect or conclusion, and of whom or what), for example "gives the parasite rate of children
under one in the sprayed villages after spraying: an estimate of a population characteristic". A reason that
says only that the sentence states, reports or implies a result, or a finding, is not a reason."""

FLAG_PROMPT = """Below is one passage from the documents that describe a dataset, as OCR read it ({where}), cut into
sentences numbered <1>, <2>, ... (a table into rows numbered the same way). List each sentence that states or
implies a result, by its number (3 for <3>). {reason} Sentences already removed show as {mark}; do not list
them. Return an empty list when there is none.

PASSAGE
{text}"""

JUDGE_HEADING_PROMPT = """Below is one heading of a document that describes a dataset, which an automated analyst
reads above passages of that document. Does it state or imply a result? Answer true only for a finding (for
example "The fall of prevalence after spraying"); a heading that only names a topic, a method or a part of the
study ("Parasitological methods", "Results") is not one. In `why`, name the result it states, if any.

SENTENCE
{text}"""

JUDGE_SENTENCE_PROMPT = """Below is one sentence of a description of a dataset, written for an automated analyst from
the documents that describe it. Does it state or imply a result? Answer true only for a finding; a sentence about
how the study was designed or done is not one.

SENTENCE
{text}"""

AUDIT_PROMPT = """Below is what an automated analyst will be given about a dataset{part}: under [description], the
description it reads first, a summary and then every passage of the source documents (under "All snippets",
each after its ID, such as [E12]); and under [headings], the headings shown above those passages. Sentences
already removed show as {mark}. List every sentence (or heading) that states or implies a result: `where` is
the ID it is under (without the brackets; description for the summary, headings for a heading), `quote` its
exact text. {reason} Return an empty list when there is none.

{text}"""

DESCRIBE_PROMPT = """Write a short description of the dataset for an automated analyst, who reads it before every analysis:
300 to 600 words of plain English, in exactly three sections, in this order: "Where the data come from",
"How they were collected", "Known gaps and cautions".

- Use only the passages below, each under its ID ([E...]).
- One fact per sentence. Keep sentences short and words plain; explain a technical term in a few words.
- Give each sentence's `cites`: the IDs it rests on. Do not write the IDs in the sentence's text.
- Describe how the data were collected and organised; never state a result.
- Do not list or define variables.
- In "How they were collected", say how each main measurement was made: the method, what was recorded, and any
  subsample or change of method.
- Put first what an analyst needs before choosing a method: how the sample was drawn, what makes records
  non-independent, how the key measures were made, what is missing and why, and what the data cannot tell apart.

PASSAGES
{passages}"""

SOURCES = (
    "## Sources\n\n"
    "Each sentence above ends with the passages of the source documents it rests on, by id: [E12] is the record "
    "of evidence.json whose uuid is E12, and every passage is below, under All snippets. When you rely on one, "
    "cite it the same way, such as [E12] or [E3, E25], in your plan, code comments and conclusions. Any "
    "sentence of a passage that reports a result has been removed.\n"
)
ALL = "All snippets"
ALL_INTRO = (
    "Every passage of the source documents that is in evidence.json, by topic, each after its id, with any "
    f"sentence that reports a result replaced by {MARK}.\n"
)


def pmap(fn, items):
    with ThreadPoolExecutor(8) as ex:
        return list(ex.map(fn, items))


def sha(path: str, algo: str = "sha256") -> str:
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------------ the documents as blocks
def read_blocks(records: dict[str, str]) -> tuple[list[dict], dict[str, str]]:
    """Every OCR block of every document (name -> record path), in reading order: {id, doc, page, k, label,
    text, box, section, at}; and each document's text by page, as Markdown ("## page N", then its blocks a
    blank line apart; page furniture left out). k is the recogniser's block number on the page; section the
    last heading above; at where the block's text starts in its document's text.
    """
    blocks, texts = [], {}
    for di, (doc, rec) in enumerate(sorted(records.items()), 1):
        section, text = None, ""
        for page in ocr.load(rec):
            text += ("\n\n" if text else "") + f"## page {page.number}"
            for b in page.blocks:
                if b.label in FURNITURE or not b.text:
                    continue
                if b.label in HEADINGS:  # a document's title is withheld, so it names no section
                    section = (
                        " ".join(b.text.split())[:200] if b.label == "paragraph_title" else None
                    )
                text += "\n\n"
                blocks.append(
                    {
                        "id": f"{di}-{page.number}-{b.block_id}",
                        "doc": doc,
                        "page": page.number,
                        "k": b.block_id,
                        "label": b.label,
                        "text": b.text,
                        "box": [round(v, 5) for v in b.box],
                        "section": section if b.label not in HEADINGS else None,
                        "at": len(text),
                    }
                )
                text += b.text
        texts[doc] = text + "\n"
    return blocks, texts


# ------------------------------------------------------------------ sentences
def split_sentences(text: str) -> list[str]:
    """The sentences of `text`, joined by a space giving back its words. A piece that is only a number ("1.")
    or ends in an abbreviation ("Fig.", "et al.") is no sentence: it joins the next.
    """
    out: list[str] = []
    for p in re.split(r"(?<=[.;!?])\s+(?=[A-Z0-9(\[\"'«])", text):
        if not p.strip():
            continue
        if out and (
            re.fullmatch(r"\d+\.", out[-1].strip())
            or out[-1].split()[-1].lstrip("([").lower() in ABBREVIATIONS
        ):
            out[-1] += " " + p
        else:
            out.append(p)
    return out


def sentences(block: dict) -> list[str]:
    """A block's sentences, or a table's rows: the units a result is removed by."""
    if block["label"] == "table":
        return [r for r in block["text"].splitlines() if r.strip()]
    return split_sentences(block["text"])


def offsets(text: str, parts: list[str]) -> list[tuple[int, int]]:
    """Where each part sits in `text`, in order (a part's words, whatever whitespace is between them)."""
    out, at = [], 0
    for part in parts:
        m = re.compile(r"\s+".join(map(re.escape, part.split()))).search(text, at)
        out.append((m.start(), m.end()) if m else (at, at))
        at = m.end() if m else at
    return out


def numbered(parts: list[str]) -> str:
    """Sentences as the agents are shown them, <n> sentence, which no list numbering in the text looks like."""
    return "\n".join(f"<{n}> {s}" for n, s in enumerate(parts, 1))


def shown(snippet: dict) -> list[str]:
    """A snippet's sentences with those removed as the mark."""
    return [MARK if n in snippet["removed"] else s for n, s in enumerate(snippet["sentences"], 1)]


def groups(snippet: dict) -> list[tuple[int, int, list[int]]]:
    """The runs of removed sentences, each (start, end, [their numbers]) in the block's text: sentences removed
    side by side are one run, from the first's start to the last's end. One run is one mark.
    """
    at = offsets(snippet["block"]["text"], snippet["sentences"])
    out: list = []
    for n in sorted(snippet["removed"]):
        a, b = at[n - 1]
        if out and out[-1][2][-1] == n - 1:
            out[-1] = (out[-1][0], b, [*out[-1][2], n])
        else:
            out.append((a, b, [n]))
    return out


def masked(snippet: dict) -> str:
    """The block's text as agents get it: each run of removed sentences replaced by the mark, all else as it is."""
    text = snippet["block"]["text"]
    for a, b, _ in reversed(groups(snippet)):
        text = text[:a] + MARK + text[b:]
    return text


def has_text(snippet: dict) -> bool:
    """Whether anything but removed sentences is left of it."""
    return any(
        re.search(r"\w", s)
        for n, s in enumerate(snippet["sentences"], 1)
        if n not in snippet["removed"]
    )


def marks(snippet: dict) -> dict[int, int]:
    """Each removed sentence's number -> which mark in the masked text it is (0 for the first); removed
    sentences next to each other share one mark.
    """
    return {n: k for k, (_, _, ns) in enumerate(groups(snippet)) for n in ns}


# ------------------------------------------------------------------ picking and judging
def pick(team: Team, blocks: list[dict]) -> list[dict]:
    """The blocks the writer picks, as snippets E1..En in topic order then document order:
    {id, block, topic, sentences, removed: {sentence number: (why, stage)}}. A heading is never one; a block
    picked twice is one snippet, under its last topic.
    """
    chunks, cur, size = [], [], 0
    for b in (b for b in blocks if b["label"] in QUOTABLE):
        if cur and (size + len(b["text"]) > CHUNK_CHARS or cur[-1]["doc"] != b["doc"]):
            chunks.append(cur)
            cur, size = [], 0
        cur.append(b)
        size += len(b["text"])
    if cur:
        chunks.append(cur)
    topics = "; ".join(f"{k} ({h})" for k, h in TOPICS.items())

    def run(chunk):
        passages = "\n\n".join(
            f"[{b['id']}] ({b['label']}, page {b['page']})\n{b['text']}" for b in chunk
        )
        got = team.ask(
            "context_writer", Picks, PICK_PROMPT.format(topics=topics, passages=passages)
        ).picks
        ids = {b["id"] for b in chunk}
        for p in got:
            p.id = p.id.strip("[] ")
        return [p for p in got if p.id in ids]

    by_id = {b["id"]: b for b in blocks}
    picks = {
        p.id: p
        for got in pmap(run, chunks)
        for p in got
        if by_id[p.id]["label"] not in HEADINGS and re.search(r"\w", by_id[p.id]["text"])
    }
    order = list(TOPICS)
    ranked = sorted(
        picks.values(),
        key=lambda p: (
            order.index(p.topic),
            by_id[p.id]["doc"],
            by_id[p.id]["page"],
            by_id[p.id]["k"],
        ),
    )
    return [
        {
            "id": f"E{n}",
            "block": by_id[p.id],
            "topic": p.topic,
            "sentences": sentences(by_id[p.id]),
            "removed": {},
        }
        for n, p in enumerate(ranked, 1)
    ]


def flag_prompt(snippet: dict) -> str:
    block = snippet["block"]
    where = f"{block['label']}, page {block['page']}" + (
        f", under the heading {json.dumps(block['section'], ensure_ascii=False)}"
        if block.get("section")
        else ""
    )
    return FLAG_PROMPT.format(where=where, mark=MARK, text=numbered(shown(snippet)), reason=REASON)


def classify(team: Team, snippets: list[dict]) -> tuple[list[dict], int]:
    """The classifier reads each snippet with text left alone, as numbered sentences with those removed shown
    as the mark, and each sentence it names is removed. Every snippet with text left is read again, a fresh
    reply each pass, until a whole pass names none; only the spend cap bounds the passes (reaching it raises
    BudgetExceeded, and the passes paid for are kept, so a build run again resumes where it stopped).

    Returns the log of passes and how many of its numbers named no sentence.
    """
    log, ignored = [], 0
    while todo := [s for s in snippets if has_text(s)]:
        n = len(log) + 1
        replies = pmap(
            lambda s, n=n: team.ask(
                "context_classifier",
                Flags,
                flag_prompt(s),
                key=f"pass {n}",
                stage="classifier (snippets)",
            ).results,
            todo,
        )
        new = 0
        for s, flags in zip(todo, replies, strict=True):
            for f in flags:
                if not 1 <= f.sentence <= len(s["sentences"]):
                    ignored += 1
                elif f.sentence not in s["removed"]:
                    s["removed"][f.sentence] = (f.why.strip(), f"classifier pass {n}")
                    new += 1
        log.append({"pass": n, "read": len(todo), "removed": new})
        if not new:
            break
    return log, ignored


def judge(team: Team, prompts: dict[str, str], stage: str) -> tuple[dict[str, dict], list[dict]]:
    """The classifier reads each item (id -> its prompt) alone and says whether it states a result. Every item
    not yet flagged is read again, pass after pass, each a fresh reply, until a whole pass flags none; an item
    once flagged is not read again. Only the spend cap bounds the passes.

    Returns what was flagged ({id: {why, pass}}) and the log of passes.
    """
    flagged: dict[str, dict] = {}
    log: list[dict] = []
    while todo := [i for i in prompts if i not in flagged]:
        n = len(log) + 1
        verdicts = pmap(
            lambda i, n=n: team.ask(
                "context_classifier", Verdict, prompts[i], key=f"pass {n}", stage=stage
            ),
            todo,
        )
        new = {i: v for i, v in zip(todo, verdicts, strict=True) if v.result}
        flagged |= {i: {"why": v.why.strip(), "pass": n} for i, v in new.items()}
        log.append({"pass": n, "read": len(todo), "flagged": len(new)})
        if not new:
            break
    return flagged, log


# ------------------------------------------------------------------ the description
def describe(team: Team, snippets: list[dict]) -> tuple[dict[str, list], dict, dict]:
    """The description's sentences, by section (S1..S3, in the order of SECTIONS): [(text, cites)], with those
    the classifier says state a result (each read alone, until a pass flags none) in `removed`
    ({"S2.4": (why, stage)}). A sentence that cites anything not in context/, or nothing, is dropped. The
    writer's sections are taken in order and its headings are not used: a fourth section and after are dropped
    (and counted), a missing one is left empty.
    """
    given_snippets = [s for s in snippets if s["topic"] != "analysis_precedents"]
    got = team.ask(
        "context_writer",
        Description,
        DESCRIBE_PROMPT.format(
            passages="\n".join(f"[{s['id']}] ({s['topic']}) {masked(s)}" for s in given_snippets),
        ),
    )
    valid = {s["id"] for s in snippets}
    given = got.sections[: len(SECTIONS)]
    given += [None] * (len(SECTIONS) - len(given))
    sections = {  # (text, cites); brackets would end a sentence early where the check splits them
        f"S{i}": [
            (" ".join(re.sub(r"[\[\]]", "", x.text).split()), x.cites)
            for x in (sec.sentences if sec else [])
            if x.cites and all(c in valid for c in x.cites) and x.text.strip()
        ]
        for i, sec in enumerate(given, 1)
    }
    uncited = sum(len(sec.sentences) for sec in given if sec) - sum(map(len, sections.values()))
    texts = {f"{k}.{n}": t for k, sents in sections.items() for n, (t, _) in enumerate(sents, 1)}
    flagged, log = judge(
        team,
        {k: JUDGE_SENTENCE_PROMPT.format(text=t) for k, t in texts.items()},
        "classifier (description)",
    )
    removed = {k: (f["why"], f"classifier pass {f['pass']}") for k, f in flagged.items()}
    return (
        sections,
        removed,
        {"sections_given": len(got.sections), "uncited_dropped": uncited, "passes": log},
    )


def all_snippets(snippets: list[dict]) -> str:
    """The description's last section, ALL, written by code: every record of context/evidence.json, by topic (in
    the order of TOPICS) then uuid, each as masked after its id ([E12] text; a table on the lines after its id,
    as Markdown), a blank line apart.
    """
    out = [f"## {ALL}\n", ALL_INTRO]
    for topic, title in TOPICS.items():
        recs = [s for s in snippets if s["topic"] == topic]
        if recs:
            out.append(f"### {title}\n")
            out += [
                f"[{s['id']}]"
                + ("\n" if s["block"]["label"] == "table" else " ")
                + masked(s)
                + "\n"
                for s in recs
            ]
    return "\n".join(out)


def description_text(
    name: str, sections: dict, removed: dict, cited: set[str], snippets: list[dict]
) -> str:
    """The description as written: a title, the three sections under the headings of SECTIONS, each sentence
    ending with the ids of the snippets it cites that are in context/ (`cited`: [E3, E25]), how to cite, and
    then every snippet (`snippets`, all_snippets). Removed sentences are left out, and so is one that cites no
    snippet with text left.
    """
    body = [f"# {name}\n"]
    for (key, sents), heading in zip(sections.items(), SECTIONS, strict=True):
        kept = [
            (t, [c for c in cites if c in cited])
            for n, (t, cites) in enumerate(sents, 1)
            if f"{key}.{n}" not in removed
        ]
        text = " ".join(f"{t} [{', '.join(cites)}]" for t, cites in kept if cites)
        body += [f"## {heading}\n", text + "\n"]
    return "\n".join(body) + "\n" + SOURCES + "\n" + all_snippets(snippets)


# ------------------------------------------------------------------ the audit
def audit_read(team: Team, ctx: str, rnd: int) -> tuple[list[dict], dict, int]:
    """One reading by the auditor of what agents are given, as written: the description in metadata.json, which
    holds every record of evidence.json as masked (under All snippets), and the headings evidence.json shows
    above them, in parts of at most AUDIT_CHARS (cut between paragraphs), every part. Returns its findings, each
    file read with its sha256, and how many parts.
    """
    with open(os.path.join(ctx, "metadata.json")) as f:
        items = [f"{p}\n" for p in json.load(f)["description"].split("\n\n") if p.strip()]
    with open(os.path.join(ctx, "evidence.json")) as f:
        heads = sorted({r["section"] for r in records_of(json.load(f)) if r.get("section")})
    parts, cur = [], ""
    for kind, group in (("description", items), ("headings", [f"{h}\n" for h in heads])):
        if not group:
            continue
        label = f"[{kind}]\n"
        for item in group:
            for piece in [item[i : i + AUDIT_CHARS] for i in range(0, len(item), AUDIT_CHARS)]:
                if cur and len(cur) + len(piece) + 1 > AUDIT_CHARS:
                    parts.append(cur)
                    cur = ""
                if not cur or label:
                    cur += label
                    label = ""
                cur += piece + ("\n" if kind == "description" else "")
            label = ""
        cur += "\n"
        label = ""
    if cur.strip():
        parts.append(cur)

    def ask(ip):
        i, text = ip
        part = f" (part {i + 1} of {len(parts)})" if len(parts) > 1 else ""
        return team.ask(
            "context_auditor",
            Audit,
            AUDIT_PROMPT.format(part=part, mark=MARK, text=text, reason=REASON),
            key=f"round {rnd}" if rnd > 1 else "",
            stage="auditor",
        ).findings

    findings = [f.model_dump() for got in pmap(ask, list(enumerate(parts))) for f in got]
    read = {rel: sha(os.path.join(ctx, rel)) for rel in ("evidence.json", "metadata.json")}
    return findings, read, len(parts)


def _flex(quote: str) -> re.Pattern | None:
    words = quote.split()
    return re.compile(r"\s+".join(map(re.escape, words))) if words else None


def locate(
    quote: str,
    where: str,
    snippets: dict[str, dict],
    sections: dict,
    removed_d: dict,
    headings: set[str] | None = None,
) -> list[tuple[str, str, int]]:
    """The sentences an auditor's quote is: [("snippet", id, n)], [("description", key, n)] or [("heading", its
    text, 1)]. Each piece of the quote between marks is looked for, word for word, among all the sentences still
    shown, every snippet's, the description's and the headings shown (where else it is word for word, it is
    removed there too); failing that, the one sentence most like it, if close, of the snippet it names (or the
    description, for [description]), else of any. None found: [].
    """
    pieces = [p.strip() for p in quote.split(MARK) if p.strip()]
    pieces = [re.sub(r"\s*\[E\d+(?:,\s*E\d+)*\]", "", p).strip() or p for p in pieces]  # citations
    pieces = [re.sub(r"^section:\s*", "", p) or p for p in pieces]
    where = where.strip("[] ")
    units = []  # (kind, id, n, text) of every sentence still shown
    for sid, s in snippets.items():
        units += [
            ("snippet", sid, n, t) for n, t in enumerate(s["sentences"], 1) if n not in s["removed"]
        ]
    for key, sents in sections.items():
        units += [
            ("description", key, n, t)
            for n, (t, _) in enumerate(sents, 1)
            if f"{key}.{n}" not in removed_d
        ]
    units += [("heading", h, 1, h) for h in sorted(headings or ())]
    named = [u for u in units if u[1] == where] or (
        [u for u in units if u[0] == "description"]
        if where in ("description", "metadata.json", "context.md")
        else []
    )
    by: dict = {}  # each snippet's sentences, and each section's, laid end to end a space apart
    for u in units:
        by.setdefault(u[:2], []).append(u)
    laid = []
    for us in by.values():
        doc, spans = "", []
        for u in us:
            spans.append((len(doc), len(doc) + len(u[3]), u))
            doc += u[3] + " "
        laid.append((doc, spans))
    hits: list[tuple[str, str, int]] = []
    for piece in pieces:
        pat = _flex(piece)
        found = [
            u
            for doc, spans in laid
            for m in (pat.finditer(doc) if pat else [])
            for a, b, u in spans
            if a < m.end() and m.start() < b
        ]
        for pool in (named, units):
            if found or not pool:
                continue
            score = {
                u: difflib.SequenceMatcher(None, " ".join(u[3].split()), piece).ratio()
                for u in pool
            }
            best = max(score, key=score.get)
            if score[best] >= 0.8:
                found = [best]
        if not found:
            return []
        hits += [u[:3] for u in found]
    return sorted(set(hits))


# ------------------------------------------------------------------ files
def copy(src: str, dest: str) -> None:
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if not (os.path.isfile(dest) and not os.path.islink(dest) and sha(dest) == sha(src)):
        if os.path.lexists(dest):
            os.remove(dest)
        shutil.copyfile(src, dest)


def copy_into(
    srcs: list[str], folder: str, keep: tuple[str, ...] = (), dest: dict[str, str] | None = None
) -> None:
    """Copy each file into `folder`, at `dest[file]` when given and else by its name (unchanged ones are not
    copied again), then remove whatever else is there but `keep`. Nothing is removed first: a source may
    itself be in `folder`.
    """
    os.makedirs(folder, exist_ok=True)
    places = {p: (dest or {}).get(p, os.path.basename(p)) for p in srcs}
    for p, rel in places.items():
        copy(p, os.path.join(folder, rel))
    wanted = set(places.values()) | set(keep)
    for root, dirs, files in os.walk(folder, topdown=False):
        for f in files:
            if os.path.relpath(os.path.join(root, f), folder) not in wanted:
                os.remove(os.path.join(root, f))
        for d in dirs:
            path = os.path.join(root, d)
            if os.path.islink(path):
                os.remove(path)
            elif not os.listdir(path):
                os.rmdir(path)


def readme(name: str, data: list[str]) -> str:
    lines = [
        f"# {name}",
        "",
        "This folder is the dataset's documentation. Beside it, `../source/` holds the data as delivered. "
        "Both are read-only: write your outputs elsewhere.",
        "",
        "- `metadata.json`: the dataset metadata: each data file, and the description of the dataset you were "
        "given, each sentence of which cites the passages it rests on by id, such as [E12].",
        "- `evidence.json`: passages of the source documents, as a store of extracted evidence (the theorizer's "
        "TheoryStore): `extraction_schemas` describes the slots of a record, and `extraction_results` holds one "
        "result per source document, whose `extracted_data` are its passages. Each record has its `uuid` (E12), "
        "`text`, `kind` (body or table), `topic`, `page` and `section` (the heading above it). Its text is an OCR "
        "block of the document, word for word, except that any sentence reporting a result is replaced by "
        + MARK
        + ".",
        "- `../source/`: the data as delivered, in the layout it came in"
        + (" (data files: " + ", ".join(f"`{f}`" for f in data) + ")" if data else "")
        + ". Any code in it came with the data: using it is optional, and its constants and modelling choices "
        "are the choices of the project that wrote it, not facts about the data.",
        "",
        "Refer to these files by paths relative to this folder (`../source/...`, `evidence.json`) or to the data "
        "library directories you were given, never by an absolute path of the working directory you run in, "
        "which changes from one run to the next.",
        "",
        "Each E-ID is the `uuid` of a record of `evidence.json`. When you rely on a passage, cite it by its id in "
        "square brackets, such as [E12] or [E3, E25], in your plan, code comments and conclusions.",
        "",
    ]
    return "\n".join(lines)


def metadata(name: str, description: str, root: str, data: list[str]) -> dict:
    """metadata.json: what AutoDS's own builder writes for the data files given as dataset paths (each file's
    name, an empty description, and for a .csv or .tsv its column names), with each file named by its path from
    context/ (../source/<its path in source/>), and the description. `data`: the data files' paths in source/.
    """
    from pathlib import Path

    from autodiscovery.easy import _build_metadata

    got = _build_metadata(
        name=name,
        description=description,
        domain=None,
        intent=None,
        dataset_paths=[Path(root, "source", f) for f in data],
        dataset_descriptions=None,
        work_dir=root,
    )
    for d, rel in zip(got["datasets"], data, strict=True):
        d["name"] = f"../source/{rel}"
    return got


def records_of(store: dict) -> list[dict]:
    """Every record of a TheoryStore's extraction results, in order."""
    return [r for res in store["extraction_results"].values() for r in res["extracted_data"]]


def evidence_store(
    snippets: list[dict], docs: list[str], model: str, verbatim: bool, gone: set[str] = frozenset()
) -> dict:
    """evidence.json, as the theorizer's TheoryStore: one ExtractionSchema and one ExtractionResult per document
    (`docs`, in order; paper_id is the document's name), each record a snippet under its uuid (E12), in uuid
    order. For context/ (`verbatim` False) a record's text is masked and a heading in `gone` is left out; for
    withheld/ the text and heading are as the document has them, with where the record is.
    """
    slots = WITHHELD_SLOTS if verbatim else SLOTS
    schema = {
        "id": SCHEMA_ID,
        "schema": [{"name": n, "type": t, "description": d} for n, t, d in slots],
        "extraction_query": (
            "Passages of the documents that describe the dataset, on how the data were produced and are "
            "organised"
            + (
                ", word for word, with where each is."
                if verbatim
                else f", each sentence that reports a result replaced by {MARK}."
            )
        ),
        "model_str": model,
    }
    results = {}
    for i, doc in enumerate(docs, 1):
        records = []
        for s in (s for s in snippets if s["block"]["doc"] == doc):
            b = s["block"]
            section = b.get("section") if verbatim or b.get("section") not in gone else None
            rec = {
                "uuid": s["id"],
                "text": b["text"] if verbatim else masked(s),
                "kind": "table" if b["label"] == "table" else "body",
                "topic": s["topic"],
                "page": b["page"],
                "section": section,
            }
            if verbatim:
                rec |= {
                    "char_start": b["at"],
                    "char_end": b["at"] + len(b["text"]),
                    "ocr_block": b["id"],
                    "boxes": [" ".join(f"{v:.5f}" for v in b["box"])],
                }
            records.append(rec)
        results[f"extraction-result-{i}"] = {
            "id": f"extraction-result-{i}",
            "paper_id": doc,
            "extraction_schema_id": SCHEMA_ID,
            "extracted_data": records,
            "model_str": model,
        }
    return {
        "theories": {},
        "extraction_schemas": {SCHEMA_ID: schema},
        "extraction_results": results,
        "theory_evaluations": {},
    }


def papers_store(texts: dict[str, str], titles: dict[str, str]) -> dict:
    """withheld/papers.json, as the theorizer's PaperStoreFile: each document under its name, with its title as
    OCR read it and its OCR text by page (the text a record's char_start and char_end are offsets into).
    """
    return {
        "paperstore": {
            doc: {"status": "full-text", "title": titles.get(doc), "paper_markdown": text}
            for doc, text in texts.items()
        },
        "paperstore_lut": {t: doc for doc, t in titles.items() if t},
    }


def removed_list(snippets: list[dict]) -> list[dict]:
    """Every sentence removed from a snippet, R1..Rn in snippet then sentence order: what results.json and
    build.json say of it.
    """
    out = []
    for s in snippets:
        if not s["removed"]:
            continue
        at = offsets(s["block"]["text"], s["sentences"])
        mark = marks(s)
        for n, (why, stage) in sorted(s["removed"].items()):
            a, b = at[n - 1]
            out.append(
                {
                    "id": f"R{len(out) + 1}",
                    "snippet": s["id"],
                    "n": n,
                    "text": s["block"]["text"][a:b] or s["sentences"][n - 1],
                    "why": why,
                    "stage": stage,
                    "marker": mark[n],
                    "char_start": a,
                    "char_end": b,
                    **{k: s["block"][k] for k in ("doc", "page", "k", "box")},
                }
            )
    return out


def results_list(removed: list[dict]) -> list[dict]:
    """withheld/results.json: one theorizer EvidenceRef per removed sentence: `text` the reason it reports a
    result, `uuids` the record it came from; and its id (R#), the sentence, the stage that removed it, which
    mark in the record's masked text it is (`marker`, from 0) and where it is in the record's verbatim text.
    """
    return [
        {
            "text": r["why"],
            "uuids": [r["snippet"]],
            "id": r["id"],
            "sentence": r["text"],
            "stage": r["stage"],
            "marker": r["marker"],
            "char_start": r["char_start"],
            "char_end": r["char_end"],
        }
        for r in removed
    ]


def judge_headings(team: Team, snippets: list[dict]) -> tuple[dict, list[dict]]:
    """The classifier reads each heading above a snippet alone, pass after pass until a pass flags none.
    Returns those that state a result ({heading: (why, stage)}) and the log of passes.
    """
    heads = sorted({s["block"]["section"] for s in snippets if s["block"].get("section")})
    flagged, log = judge(
        team,
        {h: JUDGE_HEADING_PROMPT.format(text=h) for h in heads},
        "classifier (headings)",
    )
    return {h: (f["why"], f"classifier pass {f['pass']}") for h, f in flagged.items()}, log


def dump(x) -> str:
    return json.dumps(x, indent=1, ensure_ascii=False) + "\n"


WITHHELD_FILES = ("evidence.json", "papers.json", "results.json")


def build(
    root: str,
    name: str | None,
    pdfs: list[str],
    records: dict[str, str],
    source: dict[str, str],
    team: Team,
) -> dict:
    """Write the dataset at `root` (WORKSPACE/data/<name>): context/, source/, withheld/ and .context/build.json.
    `records`: PDF path -> its OCR record; `source`: each file of the data as delivered -> its path in source/.
    """
    ctx, withheld = os.path.join(root, "context"), os.path.join(root, "withheld")
    copy_into(list(source), os.path.join(root, "source"), dest=source)
    # withheld/ holds the documents, their OCR records (put there by ocr_records) and the build's own files
    copy_into(
        pdfs,
        withheld,
        keep=(*WITHHELD_FILES, *sorted({os.path.basename(r) for r in records.values()})),
    )
    for rel in os.listdir(ctx) if os.path.isdir(ctx) else []:  # an older build's files
        if rel not in ("README.md", "metadata.json", "evidence.json"):
            path = os.path.join(ctx, rel)
            shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
    data_names = sorted(r for r in source.values() if r.lower().endswith(DATA))
    name = name or os.path.basename(os.path.normpath(root))
    by_doc = {os.path.basename(p): records[p] for p in pdfs}
    docs = sorted(by_doc)

    blocks, texts = read_blocks(by_doc)
    # a document's title: its title blocks on the first page that has one, in reading order
    titles: dict[str, str] = {}
    title_page: dict[str, int] = {}
    for b in blocks:
        if b["label"] == "doc_title" and title_page.setdefault(b["doc"], b["page"]) == b["page"]:
            titles[b["doc"]] = " ".join(f"{titles.get(b['doc'], '')} {b['text']}".split())
    picked = pick(team, blocks)
    passes, ignored = classify(team, picked)
    gone, heading_passes = judge_headings(team, picked)
    print(
        f"context: {len(blocks):,} OCR blocks, {len(picked)} picked, "
        f"{sum(map(len, (s['removed'] for s in picked)))} result sentences removed, "
        f"{sum(map(has_text, picked))} records with text left ({len(passes)} classifier passes), "
        f"{len(gone)} heading(s) left out"
    )

    in_context = [s for s in picked if has_text(s)]
    sections, removed_d, dmeta = describe(team, in_context)

    def write(rel, text, where=ctx):
        os.makedirs(os.path.dirname(os.path.join(where, rel)), exist_ok=True)
        with open(os.path.join(where, rel), "w") as f:
            f.write(text)

    def write_all():
        """context/ and withheld/ as the records, headings and description now stand."""
        description = description_text(
            name, sections, removed_d, {s["id"] for s in picked if has_text(s)}, picked
        )
        size["chars"], size["tokens"] = len(description), round(len(description) / 4)
        write("metadata.json", dump(metadata(name, description, root, data_names)))
        write("README.md", readme(name, data_names))
        write("evidence.json", dump(evidence_store(picked, docs, team.model, False, set(gone))))
        write("evidence.json", dump(evidence_store(picked, docs, team.model, True)), withheld)
        write("papers.json", dump(papers_store(texts, titles)), withheld)
        write("results.json", dump(results_list(removed_list(picked))), withheld)

    size: dict = {}  # the description's, which every agent reads: characters, and tokens at about 4 a token
    # the audit: what it quotes is removed, and it reads everything again, until it quotes nothing
    write_all()
    by_sid = {s["id"]: s for s in picked}
    rounds, unlocated = [], []
    while True:
        rnd = len(rounds) + 1
        findings, read, parts = audit_read(team, ctx, rnd)
        # each quote is looked for in the text as the auditor read it, then all are removed together
        snippets_read = {k: s for k, s in by_sid.items() if has_text(s)}
        shown_heads = {
            s["block"]["section"]
            for s in picked
            if s["block"].get("section") and s["block"]["section"] not in gone
        }
        located = []
        for f in findings:
            quote = (f["quote"] or "").strip()
            if not quote.replace(MARK, "").strip():
                continue  # it quoted only what is removed
            hits = locate(quote, f["where"], snippets_read, sections, removed_d, shown_heads)
            if hits:
                located.append((f, hits))
            else:
                unlocated.append(f)
        redacted = 0
        for f, hits in (
            [] if unlocated else located
        ):  # an unlocated quote fails the build: nothing changes
            why = f"{f['why']}".strip()
            for kind, ident, n in hits:
                if kind == "snippet" and n not in by_sid[ident]["removed"]:
                    by_sid[ident]["removed"][n] = (why, f"audit round {rnd}")
                    redacted += 1
                elif kind == "description" and f"{ident}.{n}" not in removed_d:
                    removed_d[f"{ident}.{n}"] = (why, f"audit round {rnd}")
                    redacted += 1
                elif kind == "heading" and ident not in gone:
                    gone[ident] = (why, f"audit round {rnd}")
                    redacted += 1
        left = {s["id"] for s in picked if has_text(s)}
        for (
            key,
            sents,
        ) in sections.items():  # a sentence that cites only snippets the audit emptied goes too
            for n, (_, cites) in enumerate(sents, 1):
                if f"{key}.{n}" not in removed_d and not set(cites) & left:
                    removed_d[f"{key}.{n}"] = (
                        "cites no snippet left in context/",
                        f"audit round {rnd}",
                    )
                    redacted += 1
        rounds.append({"round": rnd, "parts": parts, "flags": len(findings), "removed": redacted})
        if unlocated or not redacted:
            break
        write_all()
    checked = {
        "model": team.audit_model,
        "rounds": rounds,
        "read": read,
        # quotes it could not find in what it read: the build fails on them (the check reads this)
        "unlocated": unlocated,
    }
    print(
        f"context: the audit ({checked['model']}) read everything {len(rounds)} time(s), removing "
        f"{sum(r['removed'] for r in rounds)} more sentence(s)"
        + (
            ""
            if not unlocated
            else f"; it quotes {len(unlocated)} passage(s) not found in what it read:\n"
            + "\n".join(
                f"    {f['where']}: {' '.join(f['quote'].split())[:200]} ({f['why']})"
                for f in unlocated
            )
        )
    )
    print(
        f"context: the description every agent reads is {size['chars']:,} characters, about "
        f"{size['tokens']:,} tokens, with all {len(picked)} snippets"
    )
    removed = removed_list(picked)
    dremoved = [
        {
            "sentence": k,
            "text": sections[k.split(".")[0]][int(k.split(".")[1]) - 1][0],
            "why": why,
            "stage": stage,
        }
        for k, (why, stage) in sorted(removed_d.items())
    ]
    state = {
        "model": team.model,
        "cost": team.cost(),
        # each document's title, as OCR read it: withheld like the results (the check looks for it)
        "dataset": {"name": name, "titles": titles},
        "summary": {
            "ocr_blocks": len(blocks),
            "picked": len(picked),
            "snippets": len(in_context := [s for s in picked if has_text(s)]),
            "emptied": len(picked) - len(in_context),
            "removed": len(removed),
            "description_size": size,
            "passes": passes,
            "ignored_sentence_numbers": ignored,
            "description": {**dmeta, "removed": dremoved},
            "headings": {
                "passes": heading_passes,
                "removed": [
                    {"text": h, "why": why, "stage": stage}
                    for h, (why, stage) in sorted(gone.items())
                ],
            },
        },
        "audit": checked,
        "documents": {
            d: {"sha1": sha(os.path.join(withheld, d), "sha1"), "ocr": os.path.basename(rec)}
            for d, rec in by_doc.items()
        },
        # where each picked block sits: its document, page, OCR block (the recogniser's number on the page),
        # box and the heading above it
        "snippets": {
            s["id"]: {k: s["block"][k] for k in ("doc", "page", "k", "label", "box", "section")}
            for s in picked
        },
        "removed": [
            {
                k: r[k]
                for k in (
                    "id",
                    "snippet",
                    "n",
                    "doc",
                    "page",
                    "k",
                    "box",
                    "text",
                    "why",
                    "stage",
                    "marker",
                    "char_start",
                    "char_end",
                )
            }
            for r in removed
        ],
    }
    os.makedirs(os.path.join(root, ".context"), exist_ok=True)
    with open(os.path.join(root, ".context", "build.json"), "w") as f:
        json.dump(state, f, indent=1, ensure_ascii=False)
    return state
