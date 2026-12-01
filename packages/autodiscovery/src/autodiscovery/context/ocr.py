"""A source document's text, from its OCR record (s2p2 `--component ocr`, PaddleOCR-VL): one record per PDF.

The record holds every page's layout blocks in reading order, each with a label (text, paragraph_title,
table, ...), its recognised content and its box in page pixels, and the PDF's SHA-1, by which a record is
matched to its PDF. Page furniture (running heads, page numbers) is left out; tables, which the recogniser
writes as HTML, become Markdown tables. Boxes are page fractions from the top left: [x0, y0, x1, y1].
"""

from __future__ import annotations

import gzip
import html
import json
import os
import re
import sys
from dataclasses import dataclass, field
from html.parser import HTMLParser

FURNITURE = {"header", "footer", "number", "header_image", "footer_image"}


@dataclass
class Block:
    label: str
    text: str
    box: tuple[float, float, float, float]
    block_id: int = -1  # Paddle's own block_id within the page


@dataclass
class Page:
    number: int
    blocks: list[Block] = field(default_factory=list)


def record_sha1(path: str) -> str:
    """The SHA-1 of the PDF an OCR record is of; ValueError if `path` is not a readable record of a read PDF."""
    try:
        with gzip.open(path, "rt") as fh:
            rec = json.load(fh)
    except (OSError, EOFError, ValueError) as e:
        raise ValueError(f"{path} is not a readable OCR record ({e})") from e
    if not isinstance(rec, dict) or not rec.get("sha1"):
        raise ValueError(f"{path}: an OCR record without the PDF's sha1")
    if "error" in rec:
        raise ValueError(f"{path}: OCR failed for this document: {rec['error']}")
    return rec["sha1"]


def find_records(paths: list[str]) -> dict[str, str]:
    """sha1 -> record path, from record files and directories searched for `*.json.gz` (an s2p2 --out).

    A named file that is not a readable record is an error (ValueError); one in a directory is skipped, with a note.
    """
    out = {}
    for p in paths:
        if os.path.isfile(p):
            out[record_sha1(p)] = p
            continue
        for f in sorted(
            os.path.join(r, f) for r, _, fs in os.walk(p) for f in fs if f.endswith(".json.gz")
        ):
            try:
                out[record_sha1(f)] = f
            except ValueError as e:
                print(f"auto-discovery: skipped {e}", file=sys.stderr)
    return out


class _Table(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self.row, self.cell, self.in_cell = [], None, [], False

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        elif tag in ("td", "th"):
            a = dict(attrs)
            self.span = (int(a.get("rowspan") or 1), int(a.get("colspan") or 1))
            self.cell, self.in_cell = [], True

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.row is not None:
            self.row.append((" ".join("".join(self.cell).split()), *self.span))
            self.in_cell = False
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None

    def handle_data(self, data):
        if self.in_cell:
            self.cell.append(data)


def table_md(content: str) -> str:
    """An HTML table as a Markdown table (cells spanning rows or columns are given once, where they start)."""
    t = _Table()
    t.feed(content)
    # Lay the cells on a grid: a cell spanning rows or columns holds its text in its first slot only.
    grid: dict[tuple[int, int], str] = {}
    for ri, row in enumerate(t.rows):
        ci = 0
        for text, rs, cs in row:
            while (ri, ci) in grid:
                ci += 1
            for dr in range(rs):
                for dc in range(cs):
                    grid[(ri + dr, ci + dc)] = text if dr == dc == 0 else ""
            ci += cs
    if not grid:
        return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", content)).split())
    width = max(c for _, c in grid) + 1
    rows = [
        [grid.get((r, c), "") for c in range(width)] for r in range(max(r for r, _ in grid) + 1)
    ]
    rows = [r for r in rows if any(r)]

    def line(r):
        return "| " + " | ".join(c.replace("|", "\\|") for c in r + [""] * (width - len(r))) + " |"

    return "\n".join([line(rows[0]), "|" + "---|" * width] + [line(r) for r in rows[1:]])


def block_text(label: str, content: str) -> str:
    content = (content or "").strip()
    if label == "table" and "<table" in content.lower():
        return table_md(content)
    return content


def load(path: str) -> list[Page]:
    with gzip.open(path, "rt") as f:
        rec = json.load(f)
    if "error" in rec:
        raise ValueError(f"{path}: OCR failed for this document: {rec['error']}")
    pages = []
    for n, result in enumerate(rec["pages"], 1):
        res = result.get("res", result)
        w, h = float(res["width"]), float(res["height"])
        page = Page(n)
        for raw in sorted(res["parsing_res_list"], key=lambda b: b["block_id"]):
            x0, y0, x1, y1 = raw["block_bbox"]
            page.blocks.append(
                Block(
                    raw["block_label"],
                    block_text(raw["block_label"], raw.get("block_content") or ""),
                    (x0 / w, y0 / h, x1 / w, y1 / h),
                    int(raw["block_id"]),
                )
            )
        pages.append(page)
    return pages
