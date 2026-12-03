"""Section-aware parser for Canadian federal legislation from Justice Laws XML.

Justice Laws publishes every Act/Regulation as XML, e.g.
  https://laws-lois.justice.gc.ca/eng/XML/I-2.5.xml          (IRPA)
  https://laws-lois.justice.gc.ca/eng/XML/SOR-2002-227.xml   (IRPR)
One chunk per section (long sections split), each tagged with its section number, heading
path, a direct section URL, and the consolidation's "current to" date for citations.
"""

from __future__ import annotations

import re
from pathlib import Path

from lxml import etree

from .ingest import Chunk

LIMS = "{http://justice.gc.ca/lims}"
BREAK_BEFORE = {"Subsection", "Paragraph", "Subparagraph", "Clause", "Subclause", "Definition",
                "Provision"}
SKIP = {"HistoricalNote", "MarginalNote", "Footnote"}
MAX_CHARS = 2500

_URL = re.compile(r"/eng/(acts|regulations)/([^/?#]+)", re.I)


def xml_url(page_url: str) -> str:
    """Map a Justice Laws page URL to its XML download URL."""
    m = _URL.search(page_url)
    if not m:
        raise ValueError(f"Not a Justice Laws act/regulation URL: {page_url}")
    return f"https://laws-lois.justice.gc.ca/eng/XML/{m.group(2).upper()}.xml"


def section_url(page_url: str, label: str) -> str:
    m = _URL.search(page_url)
    kind, code = m.group(1).lower(), m.group(2).upper()
    return f"https://laws-lois.justice.gc.ca/eng/{kind}/{code}/section-{label}.html"


def _render(el, out: list[str]) -> None:
    tag = etree.QName(el).localname if isinstance(el.tag, str) else ""
    if tag in SKIP:
        if el.tail:
            out.append(el.tail)
        return
    if tag in BREAK_BEFORE:
        out.append("\n")
    if el.text:
        out.append(el.text)
    if tag == "Label":
        out.append(" ")
    for child in el:
        _render(child, out)
    if el.tail:
        out.append(el.tail)


def render_text(el) -> str:
    out: list[str] = []
    if el.text:  # render the element itself even if its tag is skipped inside sections
        out.append(el.text)
    for child in el:
        _render(child, out)
    text = "".join(out)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*", "\n", text).strip()


def _split(text: str, limit: int = MAX_CHARS) -> list[str]:
    if len(text) <= limit:
        return [text]
    parts, cur = [], ""
    for line in text.split("\n"):
        if cur and len(cur) + len(line) + 1 > limit:
            parts.append(cur)
            cur = ""
        cur = f"{cur}\n{line}" if cur else line
    if cur:
        parts.append(cur)
    return parts


def parse(xml_bytes: bytes, doc_name: str, page_url: str) -> list[Chunk]:
    root = etree.fromstring(xml_bytes)
    current_to = root.get(f"{LIMS}current-date") or "unknown"
    version = f"current to {current_to}"
    prefix = "s."
    chunks: list[Chunk] = []
    headings: dict[int, str] = {}

    body = root.find("Body")
    if body is None:
        body = root
    for el in body.iter("Heading", "Section"):
        if el.tag == "Heading":
            level = int(el.get("level", "1"))
            title = render_text(el.find("TitleText")) if el.find("TitleText") is not None else ""
            headings = {k: v for k, v in headings.items() if k < level}
            if title:
                headings[level] = title
            continue
        # Only top-level sections (nested Section elements don't occur, but be safe)
        label_el = el.find("Label")
        if label_el is None or not (label_el.text or "").strip():
            continue
        label = label_el.text.strip()
        note = el.find("MarginalNote")
        note_text = render_text(note) if note is not None else ""
        text = render_text(el)
        if not text or text.startswith(f"{label} [Repealed"):
            continue
        path = " > ".join(headings[k] for k in sorted(headings))
        section = f"{doc_name} {prefix} {label}" + (f" ({note_text})" if note_text else "")
        for i, part in enumerate(_split(text)):
            header = f"{doc_name} section {label}. {note_text}\nPart: {path}\n"
            chunks.append(Chunk(
                doc_name=doc_name,
                text=header + part,
                section=section + (f" [part {i + 1}]" if i else ""),
                url=section_url(page_url, label),
                version=version,
                label=label,
            ))
    return chunks


def load(page_url: str = "", path: Path | None = None, doc_name: str = "") -> list[Chunk]:
    """Parse from a local XML copy (if given) or download from Justice Laws."""
    if path is not None:
        data = Path(path).read_bytes()
    else:
        import httpx

        r = httpx.get(xml_url(page_url), timeout=120, follow_redirects=True)
        r.raise_for_status()
        data = r.content
    return parse(data, doc_name, page_url)
