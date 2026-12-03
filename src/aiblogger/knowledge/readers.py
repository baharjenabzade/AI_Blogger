"""Turn uploaded documents into plain text. Shared by onboarding and knowledge ingest."""

from __future__ import annotations

from pathlib import Path

SUPPORTED = {".txt", ".md", ".pdf", ".docx", ".html", ".htm"}


def read_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in {".txt", ".md"}:
        return path.read_text(encoding="utf-8", errors="replace")
    if ext == ".pdf":
        from pypdf import PdfReader  # pip install -e ".[knowledge]"

        return "\n\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)
    if ext == ".docx":
        import docx  # python-docx

        d = docx.Document(str(path))
        parts = [p.text for p in d.paragraphs]
        for table in d.tables:
            for row in table.rows:
                parts.append(" | ".join(c.text for c in row.cells))
        return "\n".join(parts)
    if ext in {".html", ".htm"}:
        from bs4 import BeautifulSoup

        html = path.read_text(encoding="utf-8", errors="replace")
        return BeautifulSoup(html, "lxml").get_text("\n")
    raise ValueError(f"Unsupported file type {ext}; supported: {sorted(SUPPORTED)}")
