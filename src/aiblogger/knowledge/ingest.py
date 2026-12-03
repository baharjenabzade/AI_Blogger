"""Load a company's documents into its own knowledge base (RAG).

Sources:
- `knowledge_documents` in sources.yaml (URLs or local paths; parser "justice_laws" for
  Canadian legislation XML, else generic text chunking)
- every supported file dropped in companies/<slug>/knowledge/

Re-run after adding or replacing documents; the index is rebuilt from scratch so removed
documents disappear. Each chunk records its document version for citations.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..workspace import Workspace

log = logging.getLogger(__name__)

CHUNK_CHARS = 1500


@dataclass
class Chunk:
    doc_name: str
    text: str
    section: str          # e.g. "IRPR s. 205 (Canadian interests)" or "about.pdf > Pricing"
    url: str
    version: str          # e.g. "current to 2026-11-12" or "file sha1 ab12cd34, 2026-11-30"
    label: str = ""       # exact section number for legislation ("205"), else ""


def _looks_like_heading(line: str) -> bool:
    line = line.strip()
    if line.startswith("#"):
        return True
    return 0 < len(line) <= 80 and not line.endswith((".", ",", ";", ":")) and line[:1].isupper() \
        and len(line.split()) <= 10


def chunk_text(text: str, doc_name: str, url: str, version: str) -> list[Chunk]:
    """Generic chunker: pack paragraphs up to CHUNK_CHARS, tagging each chunk with the
    nearest heading so citations can point to a part of the document."""
    chunks: list[Chunk] = []
    heading, buf = "", []

    def flush():
        body = "\n".join(buf).strip()
        if body:
            section = f"{doc_name} > {heading}" if heading else doc_name
            chunks.append(Chunk(doc_name, f"{section}\n{body}", section, url, version))
        buf.clear()

    for para in re.split(r"\n\s*\n|\n(?=#)", text):
        para = para.strip()
        if not para:
            continue
        first = para.split("\n", 1)[0]
        if _looks_like_heading(first) and len(para) < 120:
            flush()
            heading = first.lstrip("# ").strip()
            continue
        if sum(len(b) for b in buf) + len(para) > CHUNK_CHARS:
            flush()
        while len(para) > CHUNK_CHARS:  # very long paragraph
            buf.append(para[:CHUNK_CHARS])
            flush()
            para = para[CHUNK_CHARS:]
        buf.append(para)
    flush()
    return chunks


def _file_version(path: Path) -> str:
    sha = hashlib.sha1(path.read_bytes()).hexdigest()[:8]
    mtime = datetime.fromtimestamp(path.stat().st_mtime).date().isoformat()
    return f"file sha1 {sha}, modified {mtime}"


def _load_file(path: Path, doc_name: str | None = None, url: str = "") -> list[Chunk]:
    from .readers import read_text

    return chunk_text(read_text(path), doc_name or path.name, url or path.as_uri(), _file_version(path))


def _load_url(url: str, doc_name: str) -> list[Chunk]:
    import httpx
    from bs4 import BeautifulSoup

    r = httpx.get(url, timeout=60, follow_redirects=True,
                  headers={"User-Agent": "Mozilla/5.0 (compatible; aiblogger)"})
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "lxml")
    for tag in soup(["script", "style", "nav", "header", "footer"]):
        tag.decompose()
    main = soup.find("main") or soup.body or soup
    text = main.get_text("\n")
    return chunk_text(text, doc_name, url, f"fetched {datetime.now().date().isoformat()}")


def collect_chunks(ws: Workspace) -> list[Chunk]:
    from . import justice_laws
    from .readers import SUPPORTED

    chunks: list[Chunk] = []
    listed_files: set[Path] = set()
    for doc in ws.sources.knowledge_documents:
        local = (ws.company_dir / doc.path) if doc.path else None
        if local:
            listed_files.add(local.resolve())
        try:
            if doc.parser == "justice_laws":
                got = justice_laws.load(page_url=doc.url, path=local, doc_name=doc.name)
            elif local:
                got = _load_file(local, doc.name, doc.url)
            else:
                got = _load_url(doc.url, doc.name)
        except Exception as e:
            log.error("Could not load %s: %s", doc.name, e)
            continue
        log.info("%s: %d chunks", doc.name, len(got))
        chunks += got

    if ws.knowledge_dir.exists():
        for f in sorted(ws.knowledge_dir.iterdir()):
            if f.suffix.lower() not in SUPPORTED or f.name.lower() == "readme.md":
                continue
            if f.resolve() in listed_files:
                continue
            try:
                got = _load_file(f)
            except Exception as e:
                log.error("Could not read %s: %s", f.name, e)
                continue
            log.info("%s: %d chunks", f.name, len(got))
            chunks += got
    return chunks


def ingest(ws: Workspace) -> int:
    """Rebuild the company's knowledge index. Returns the number of chunks stored."""
    from .store import KnowledgeStore

    chunks = collect_chunks(ws)
    KnowledgeStore(ws.data_dir / "knowledge").build(chunks, ws.settings.embeddings.get("model"))
    return len(chunks)
