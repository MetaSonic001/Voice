"""Document parsers. Each turns a file into ordered Blocks (headings, paragraphs, list items, tables).

- DOCX: native OOXML reader (keeps bold headings, lists and tables)
- PDF: pdfplumber (text PDFs; tables keep rows, cells and merged headers)
- XLSX / CSV: direct table reader (optionally only some sheets)
- MD / TXT: plain text with Markdown headings, bullets and tables
- HTML, PPTX, JSON: standard library readers
"""

import csv
import io
import json
import logging
import re
import zipfile
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree as ET

from app.domain import Block, ParsedDoc

logger = logging.getLogger(__name__)
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

SUPPORTED_TYPES = {"pdf", "docx", "pptx", "xlsx", "csv", "tsv", "md", "txt", "html", "json", "passages"}


def heading_level(text: str, product_prefixes: tuple[str, ...]) -> int:
    return 1 if product_prefixes and text.startswith(product_prefixes) else 2


def looks_like_heading(text: str, bold: bool, is_list: bool) -> bool:
    words = text.split()
    if is_list or not bold or not words or len(text) > 80 or len(words) > 12:
        return False
    end = text.rstrip()[-1]
    return end not in ".,;" and not (end == ":" and len(words) > 4)


class DocxParser:
    def parse(self, path: Path, options: dict) -> ParsedDoc:
        prefixes = tuple(options.get("product_prefixes") or ())
        root = ET.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
        blocks: list[Block] = []
        stats = {"paragraphs": 0, "headings": 0, "list_items": 0, "tables": 0}
        for el in root.find(W + "body"):
            if el.tag == W + "p":
                text = _para_text(el)
                if not text:
                    continue
                is_list = el.find(f"{W}pPr/{W}numPr") is not None
                style = el.find(f"{W}pPr/{W}pStyle")
                style = style.get(W + "val", "") if style is not None else ""
                if style.lower().startswith(("heading", "title")):
                    level = 1 if style.lower() in ("title", "heading1") else heading_level(text, prefixes)
                    blocks.append(Block("heading", text, level))
                    stats["headings"] += 1
                elif looks_like_heading(text, _mostly_bold(el), is_list):
                    blocks.append(Block("heading", text, heading_level(text, prefixes)))
                    stats["headings"] += 1
                elif is_list:
                    blocks.append(Block("list", text))
                    stats["list_items"] += 1
                else:
                    blocks.append(Block("para", text))
                    stats["paragraphs"] += 1
            elif el.tag == W + "tbl":
                rows = []
                for tr in el.iter(W + "tr"):
                    cells = [" / ".join(t for p in tc.iter(W + "p") if (t := _para_text(p))) for tc in tr.iter(W + "tc")]
                    if any(cells):
                        rows.append(cells)
                if rows:
                    blocks.append(Block("table", rows=rows))
                    stats["tables"] += 1
        return ParsedDoc(blocks, {"parser": "docx-native", **stats})


def _para_text(p) -> str:
    return re.sub(r"\s+", " ", "".join(t.text or "" for t in p.iter(W + "t"))).strip()


def _mostly_bold(p) -> bool:
    bold = total = 0
    for r in p.iter(W + "r"):
        n = sum(len(t.text or "") for t in r.iter(W + "t"))
        b = r.find(f"{W}rPr/{W}b")
        is_bold = b is not None and b.get(W + "val", "true") not in ("0", "false")
        total += n
        bold += n if is_bold else 0
    return total > 0 and bold / total >= 0.6


class PdfParser:
    """Text PDFs via pdfplumber (reads the PDF's own text and ruling lines; no ML models).

    Tables keep their rows and cells: a merged cell comes back as None, an empty cell as "". Text outside
    tables becomes headings (short bold lines) and paragraphs. Scanned PDFs have no text layer and are rejected.
    """

    def parse(self, path: Path, options: dict) -> ParsedDoc:
        import pdfplumber

        prefixes = tuple(options.get("product_prefixes") or ())
        blocks: list[Block] = []
        margin: list[tuple[int, str]] = []  # (index in blocks, normalised text) of lines in the top/bottom margin
        stats = {"pages": 0, "paragraphs": 0, "headings": 0, "tables": 0}
        with pdfplumber.open(path) as pdf:
            stats["pages"] = len(pdf.pages)
            for page in pdf.pages:
                band = page.height * 0.07  # running headers and footers live in the top/bottom 7% of a page
                tables = page.find_tables()
                boxes = [t.bbox for t in tables]
                items = [(t.bbox[1], t) for t in tables]
                items += [(line["top"], line) for line in page.filter(lambda o: not _inside(o, boxes)).extract_text_lines()]
                prev_bottom = None
                for _, item in sorted(items, key=lambda x: x[0]):
                    if not isinstance(item, dict):  # a table
                        rows = [[None if c is None else re.sub(r"\s+", " ", c).strip() for c in row] for row in item.extract()]
                        rows = [r for r in rows if any(r)]
                        if rows:
                            blocks.append(Block("table", rows=rows))
                            stats["tables"] += 1
                        prev_bottom = None
                        continue
                    text = re.sub(r"\s+", " ", item["text"]).strip()
                    if not text or _PAGE_NO.fullmatch(text) or _TOC_LINE.search(text):  # page numbers, contents lines
                        continue
                    # A line in the top/bottom margin may be a running header/footer: keep it as its own block
                    # (never merged with body text) so it can be dropped below if it repeats on many pages.
                    in_margin = item["top"] < band or item["bottom"] > page.height - band
                    if in_margin:
                        margin.append((len(blocks), re.sub(r"\d+", "#", text.lower())))
                    chars = item["chars"]
                    bold = sum("bold" in c["fontname"].lower() for c in chars) >= 0.6 * len(chars)
                    size = chars[0]["size"]
                    if looks_like_heading(text, bold, False):
                        blocks.append(Block("heading", text, heading_level(text, prefixes)))
                        stats["headings"] += 1
                    elif (not in_margin and blocks and blocks[-1].kind == "para" and prev_bottom is not None
                          and item["top"] - prev_bottom < size * 0.8):  # next line of the same paragraph
                        blocks[-1].text += " " + text
                    else:
                        blocks.append(Block("para", text))
                        stats["paragraphs"] += 1
                    prev_bottom = None if in_margin else item["bottom"]
                page.close()  # free the page's parsed objects: memory stays flat for 500+ page files
        blocks = _drop_running_lines(blocks, margin, stats)
        if not blocks:
            raise ValueError("no text found in the PDF (scanned image?) - only text PDFs are supported")
        return ParsedDoc(blocks, {"parser": "pdfplumber", **stats})


_PAGE_NO = re.compile(r"(page\s*)?\d+(\s*(of|/)\s*\d+)?", re.I)
_TOC_LINE = re.compile(r"(\.\s?){4,}\s*\d+$")  # "Fixed Deposits ........ 37" (table of contents)


def _drop_running_lines(blocks: list[Block], margin: list[tuple[int, str]], stats: dict) -> list[Block]:
    """Remove running headers/footers: a margin line that repeats on at least half the pages (and 3+ pages) is
    kept once, where it first appears. In a long document the copies would otherwise sit in hundreds of
    passages and blur the search."""
    from collections import Counter

    counts = Counter(key for _, key in margin)
    repeated = {key for key, n in counts.items() if n >= max(3, stats["pages"] // 2)}
    first: dict[str, int] = {}
    for i, key in margin:
        first.setdefault(key, i)
    drop = {i for i, key in margin if key in repeated and first[key] != i}  # the first one stays (e.g. the title)
    stats["running_lines_removed"] = len(drop)
    return [b for i, b in enumerate(blocks) if i not in drop]


def _inside(obj: dict, boxes: list) -> bool:
    x, y = (obj.get("x0", 0) + obj.get("x1", 0)) / 2, (obj.get("top", 0) + obj.get("bottom", 0)) / 2
    return any(x0 <= x <= x1 and top <= y <= bottom for x0, top, x1, bottom in boxes)


def _cell(v) -> str:
    if v is None or (isinstance(v, float) and v != v):
        return ""
    if isinstance(v, (datetime, date)):
        return v.strftime("%d-%b-%Y")
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return re.sub(r"\s+", " ", str(v)).strip()


class TableFileParser:
    """XLSX (all sheets, or only `options.sheets`) and CSV. First non-empty row is the header."""

    def parse(self, path: Path, options: dict) -> ParsedDoc:
        blocks: list[Block] = []
        if path.suffix.lower() in (".csv", ".tsv"):
            from app.services.kbclean import decode

            text = decode(path.read_bytes())[0].replace("\0", "")
            first = text.split("\n", 1)[0]
            mark = "\t" if path.suffix.lower() == ".tsv" else max(",;\t", key=first.count)  # Excel in some regions writes ";"
            rows = [[_cell(c) for c in r] for r in csv.reader(io.StringIO(text), delimiter=mark)]
            sheets = {path.stem: rows}
        else:
            from openpyxl import load_workbook

            wanted = {s.strip().lower() for s in options.get("sheets") or []}
            wb = load_workbook(path, read_only=True, data_only=True)
            sheets = {
                ws.title: [[_cell(c) for c in r] for r in ws.iter_rows(values_only=True)]
                for ws in wb.worksheets
                if not wanted or ws.title.strip().lower() in wanted
            }
            wb.close()
        report = {"parser": "table", "sheets": {}}
        for name, rows in sheets.items():
            rows = [r for r in rows if any(c for c in r)]
            if not rows:
                continue
            width = max(i + 1 for r in rows for i, c in enumerate(r) if c)
            rows = [r[:width] + [""] * (width - len(r[:width])) for r in rows]
            blocks.append(Block("heading", name, 1))
            blocks.append(Block("table", rows=rows))
            report["sheets"][name] = len(rows) - 1
        report["tables"] = len(report["sheets"])
        return ParsedDoc(blocks, report)


class TextParser:
    """Plain text and Markdown. Lines stay apart: in scraped text each line is an item, a label or a table row, and
    glued together they read as one endless sentence. Only a sentence wrapped at the page width is put back together."""

    def parse(self, path: Path, options: dict) -> ParsedDoc:
        from app.services.kbclean import decode, split_header

        text, lost = decode(path.read_bytes())
        doc = self.parse_text(split_header(text)[1])
        doc.report["lost_characters"] = round(lost, 3)
        return doc

    def parse_text(self, text: str) -> ParsedDoc:
        blocks: list[Block] = []
        grid: list[list[str]] = []  # rows of a Markdown table
        open_line = False  # the last line may go on in the next one

        def close_grid():
            if len(grid) > 1:
                blocks.append(Block("table", rows=[*grid]))
            elif grid:
                blocks.append(Block("para", " | ".join(grid[0])))
            grid.clear()

        for raw in text.replace("\0", " ").splitlines():
            line = raw.strip()
            if line.startswith("|") and line.endswith("|") and line.count("|") > 2:  # | a | b |
                cells = [c.strip() for c in line.strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                    grid.append(cells)
                open_line = False
                continue
            close_grid()
            if not line or re.fullmatch(r"#{1,6}|[-=_*]{3,}", line):
                open_line = False
            elif m := re.match(r"^(#{1,6})\s+(.*)", line):
                blocks.append(Block("heading", m.group(2).strip(), 1 if len(m.group(1)) == 1 else 2))
                open_line = False
            elif m := re.match(r"^[-*•]\s+(.*)", line):
                blocks.append(Block("list", m.group(1).strip()))
                open_line = len(line) >= 60
            elif open_line and line[0].islower() and " | " not in line:
                blocks[-1].text += " " + line
                open_line = len(line) >= 60 and line[-1] not in ".:;!?"
            else:
                blocks.append(Block("para", line))
                open_line = len(line) >= 60 and line[-1] not in ".:;!?" and " | " not in line
        close_grid()
        return ParsedDoc(blocks, {"parser": "text", "blocks": len(blocks)})


class HtmlParser:
    """A saved web page (standard library): headings, paragraphs, list items and tables. Scripts, styles, forms' controls
    and menus (<nav>) are not text; everything else is kept."""

    def parse(self, path: Path, options: dict) -> ParsedDoc:
        from app.services.kbclean import decode

        reader = _HtmlReader()
        reader.feed(decode(path.read_bytes())[0])
        reader.close()
        reader.flush()
        return ParsedDoc(reader.blocks, {"parser": "html", "blocks": len(reader.blocks)})


class _HtmlReader(HTMLParser):
    SKIP = {"script", "style", "noscript", "template", "svg", "nav", "select", "button", "iframe", "title"}
    LINE = {"p", "div", "li", "br", "section", "article", "header", "footer", "main", "ul", "ol", "dt", "dd", "blockquote",
            "h1", "h2", "h3", "h4", "h5", "h6", "table", "tr", "hr", "figcaption", "summary", "details", "label"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks: list[Block] = []
        self._text, self._kind, self._skip = "", "para", 0
        self._rows: list | None = None
        self._depth = 0  # a table inside a table is read as text of its cell

    def flush(self, kind: str = "para") -> None:
        text = re.sub(r"\s+", " ", self._text).strip()
        if text:
            level = 1 if self._kind == "h1" else 2
            self.blocks.append(Block("heading", text, level) if self._kind[0] == "h" and self._kind[1:].isdigit()
                               else Block("list" if self._kind == "li" else "para", text))
        self._text, self._kind = "", kind

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "table":
            self._depth += 1
            if self._depth == 1:
                self.flush()
                self._rows = []
        elif self._depth:
            if self._depth == 1 and tag == "tr":
                self._rows.append([])
            elif self._depth == 1 and tag in ("td", "th"):
                if not self._rows:
                    self._rows.append([])
                self._rows[-1].append("")
                span = dict(attrs).get("colspan") or "1"
                self._span = min(int(span), 30) if span.isdigit() else 1
            elif tag in self.LINE:
                self._cell(" ")
        elif tag in self.LINE:
            self.flush(tag if tag == "li" or re.fullmatch(r"h[1-6]", tag) else "para")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag == "table" and self._depth:
            self._depth -= 1
            if not self._depth:
                rows = [[None if c is None else re.sub(r"\s+", " ", c).strip() for c in r] for r in self._rows]
                if rows := [r for r in rows if any(r)]:
                    self.blocks.append(Block("table", rows=rows))
                self._rows = None
        elif self._depth:
            if self._depth == 1 and tag in ("td", "th") and self._rows and self._rows[-1]:
                self._rows[-1] += [None] * (getattr(self, "_span", 1) - 1)  # a merged cell covers the next columns
                self._span = 1
        elif tag in self.LINE:
            self.flush()

    def _cell(self, data: str) -> None:
        if self._rows and self._rows[-1]:
            at = max((i for i, c in enumerate(self._rows[-1]) if c is not None), default=None)
            if at is not None:
                self._rows[-1][at] += data

    def handle_data(self, data):
        if self._skip:
            return
        if self._depth:
            self._cell(data)
        else:
            self._text += data


class PptxParser:
    """PowerPoint: each slide's text and tables, read from the file's own XML like the Word reader."""

    A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"

    def parse(self, path: Path, options: dict) -> ParsedDoc:
        blocks: list[Block] = []
        with zipfile.ZipFile(path) as z:
            slides = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                            key=lambda n: int(re.search(r"\d+", n.rsplit("/", 1)[1])[0]))
            for name in slides:
                root, first = ET.fromstring(z.read(name)), True
                in_table = {p for t in root.iter(self.A + "tbl") for p in t.iter(self.A + "p")}
                for el in root.iter():
                    if el.tag == self.A + "tbl":
                        rows = [[" ".join(self._text(p) for p in tc.iter(self.A + "p")).strip() for tc in tr.iter(self.A + "tc")]
                                for tr in el.iter(self.A + "tr")]
                        if rows := [r for r in rows if any(r)]:
                            blocks.append(Block("table", rows=rows))
                    elif el.tag == self.A + "p" and el not in in_table and (text := self._text(el)):
                        blocks.append(Block("heading" if first and len(text) <= 100 else "para", text))
                        first = False
        return ParsedDoc(blocks, {"parser": "pptx-native", "slides": len(slides)})

    def _text(self, p) -> str:
        return re.sub(r"\s+", " ", "".join(t.text or "" for t in p.iter(self.A + "t"))).strip()


class JsonParser:
    """JSON or JSON Lines without a text field of its own: each record becomes "name: value | name: value". (Files whose
    records are pages or passages are taken apart before this, in services/kbupload.py.)"""

    def parse(self, path: Path, options: dict) -> ParsedDoc:
        from app.services.kbclean import decode

        blocks: list[Block] = []
        self._walk(read_json(decode(path.read_bytes())[0]), "", blocks)
        return ParsedDoc(blocks, {"parser": "json", "blocks": len(blocks)})

    def _walk(self, node, name: str, out: list[Block]) -> None:
        if isinstance(node, dict):
            plain = {k: v for k, v in node.items() if not isinstance(v, (dict, list))}
            nested = {k: v for k, v in node.items() if isinstance(v, (dict, list)) and v}
            for k in [k for k, v in nested.items() if isinstance(v, list) and not any(isinstance(x, (dict, list)) for x in v)]:
                plain[k] = ", ".join(str(x) for x in nested.pop(k))
            line = " | ".join(f"{k}: {v}" for k, v in plain.items() if v not in (None, ""))
            if line:
                out.append(Block("para", line))
            for k, v in nested.items():
                out.append(Block("heading", f"{name} › {k}" if name else str(k)))
                self._walk(v, f"{name} › {k}" if name else str(k), out)
        elif isinstance(node, list):
            for x in node:
                self._walk(x, name, out)
        elif node not in (None, ""):
            out.append(Block("para", str(node)))


def read_json(text: str):
    """JSON, or JSON Lines (one record a line)."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        try:
            return [json.loads(line) for line in text.splitlines() if line.strip()]
        except json.JSONDecodeError as e:
            raise ValueError(f"not valid JSON: {e}") from None


class PassagesParser:
    """Passages somebody else already cut (they came with ready-made vectors): kept exactly as they are."""

    def parse(self, path: Path, options: dict) -> ParsedDoc:
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        return ParsedDoc([Block("passage", r["text"], rows=[[r.get("section") or ""]]) for r in rows],
                         {"parser": "ready-made passages", "blocks": len(rows)})


class ParserRouter:
    def __init__(self):
        table, text = TableFileParser(), TextParser()
        self._by_type = {"docx": DocxParser(), "pdf": PdfParser(), "xlsx": table, "csv": table, "tsv": table, "md": text,
                         "txt": text, "html": HtmlParser(), "pptx": PptxParser(), "json": JsonParser(), "passages": PassagesParser()}

    def parse(self, path: Path, file_type: str, options: dict) -> ParsedDoc:
        return self._by_type[file_type].parse(path, options)
