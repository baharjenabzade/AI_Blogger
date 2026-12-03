"""Check a company's priority sources for new items, with one generic watcher for every site:

- kind=rss     -> parse the feed (RSS or Atom)
- kind=sitemap -> newest URLs by <lastmod>
- kind=page    -> fetch the page; if its text changed since last check, the LLM lists the
                  news/update items on it (title, link, date, summary)

State lives in data/<slug>/sources.db: which items were already seen, and a hash of each
page's text so unchanged pages cost no LLM call. State is only written by `commit()`,
after the research brief succeeds, so a failed run doesn't hide items from the next one.
"""

from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin

from pydantic import BaseModel

from ..config import Source
from ..llm import LLM, render
from ..workspace import Workspace

log = logging.getLogger(__name__)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
MAX_PAGE_CHARS = 12_000
MAX_ENTRIES_PER_SOURCE = 25
MIN_PAGE_CHARS = 300   # less than this usually means the content is loaded by JavaScript


@dataclass
class RawEntry:
    source: Source
    title: str
    url: str
    published: date | None = None
    summary: str = ""

    @property
    def key(self) -> str:
        return self.url or f"{self.source.name}:{self.title}"


@dataclass
class SourceCheck:
    entries: list[RawEntry] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    page_hashes: dict[str, str] = field(default_factory=dict)


# ---------- state ----------


class SourceState:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS seen (key TEXT PRIMARY KEY, source TEXT, title TEXT,
                                                 first_seen TEXT);
                CREATE TABLE IF NOT EXISTS pages (url TEXT PRIMARY KEY, hash TEXT, checked TEXT);
            """)

    def _conn(self):
        return sqlite3.connect(self.db_path)

    def seen_keys(self) -> set[str]:
        with self._conn() as c:
            return {r[0] for r in c.execute("SELECT key FROM seen")}

    def page_hash(self, url: str) -> str | None:
        with self._conn() as c:
            r = c.execute("SELECT hash FROM pages WHERE url = ?", (url,)).fetchone()
        return r[0] if r else None

    def commit(self, check: SourceCheck) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        with self._conn() as c:
            c.executemany("INSERT OR IGNORE INTO seen VALUES (?, ?, ?, ?)",
                          [(e.key, e.source.name, e.title, now) for e in check.entries])
            c.executemany("INSERT OR REPLACE INTO pages VALUES (?, ?, ?)",
                          [(u, h, now) for u, h in check.page_hashes.items()])


# ---------- fetching + parsing ----------


def fetch(url: str, timeout: float = 45.0) -> bytes:
    import httpx

    r = httpx.get(url, timeout=timeout, follow_redirects=True, headers={"User-Agent": UA})
    r.raise_for_status()
    return r.content


_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"


def parse_date(text: str | None) -> date | None:
    """Best-effort date parsing for the formats government sites use."""
    if not text:
        return None
    text = text.strip()
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", text)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            return None
    for pattern, fmt in (
        (rf"(?:{_MONTHS}) \d{{1,2}},? \d{{4}}", "%B %d %Y"),
        (rf"\d{{1,2}} (?:{_MONTHS}),? \d{{4}}", "%d %B %Y"),
        (r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.? \d{1,2},? \d{4}", "%b %d %Y"),
    ):
        m = re.search(pattern, text)
        if m:
            s = m.group(0).replace(",", "").replace(".", "").replace("Sept", "Sep")
            try:
                return datetime.strptime(s, fmt).date()
            except ValueError:
                continue
    return None


def read_feed(src: Source, content: bytes) -> list[RawEntry]:
    import feedparser

    feed = feedparser.parse(content)
    out = []
    for e in feed.entries[:MAX_ENTRIES_PER_SOURCE]:
        published = None
        for attr in ("published_parsed", "updated_parsed"):
            t = e.get(attr)
            if t:
                published = date(t.tm_year, t.tm_mon, t.tm_mday)
                break
        summary = re.sub(r"<[^>]+>", " ", e.get("summary", "")).strip()
        out.append(RawEntry(src, e.get("title", "").strip(), e.get("link", ""), published, summary[:600]))
    return out


def read_sitemap(src: Source, content: bytes) -> list[RawEntry]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(content, "xml")
    rows = []
    for u in soup.find_all("url"):
        loc = u.find("loc")
        if loc:
            lastmod = u.find("lastmod")
            rows.append((parse_date(lastmod.text) if lastmod else None, loc.text.strip()))
    rows.sort(key=lambda r: r[0] or date.min, reverse=True)
    return [RawEntry(src, url.rstrip("/").rsplit("/", 1)[-1].replace("-", " "), url, d)
            for d, url in rows[:MAX_ENTRIES_PER_SOURCE]]


def page_text(html: bytes, base_url: str) -> str:
    """Main text of a page, with links written inline as 'text <url>' for the LLM."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "nav", "header", "footer", "form", "svg"]):
        tag.decompose()
    main = soup.find("main") or soup.find(attrs={"role": "main"}) or soup.body or soup
    for a in main.find_all("a", href=True):
        label = a.get_text(" ", strip=True)
        if label and not a["href"].startswith(("#", "mailto:", "javascript:")):
            a.replace_with(f"{label} <{urljoin(base_url, a['href'])}>")
    text = main.get_text("\n")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()


class _PageItem(BaseModel):
    title: str
    url: str = ""
    published: str = "unknown"
    summary: str = ""


class _PageItems(BaseModel):
    items: list[_PageItem] = []


PAGE_PROMPT = """Below is the text of the web page "$name" ($url), with links shown as <url>.
List the news items, announcements, draws or rule updates on it, newest first (max $max).
For each: title, url (from the page; empty if none), published date as YYYY-MM-DD
("unknown" if the page doesn't say — never guess), and a one-sentence summary.
Ignore navigation, menus and generic program descriptions.

Return JSON matching this schema: $schema

Page text:
$text
"""


def read_page(src: Source, html: bytes, llm: LLM) -> tuple[list[RawEntry], str]:
    text = page_text(html, src.url)[:MAX_PAGE_CHARS]
    digest = hashlib.sha1(text.encode()).hexdigest()
    prompt = render(PAGE_PROMPT, name=src.name, url=src.url, max=MAX_ENTRIES_PER_SOURCE,
                    schema=_PageItems.model_json_schema(), text=text)
    result = llm.complete_json(prompt, _PageItems, role="fast")
    entries = [RawEntry(src, i.title.strip(), i.url.strip(), parse_date(i.published), i.summary.strip())
               for i in result.items if i.title.strip()]
    return entries, digest


# ---------- main entry ----------


def check_priority_sources(ws: Workspace, llm: LLM, max_age_days: int = 45,
                           state: SourceState | None = None) -> SourceCheck:
    state = state or SourceState(ws.data_dir / "sources.db")
    seen = state.seen_keys()
    cutoff = date.today() - timedelta(days=max_age_days)
    check = SourceCheck()

    for src in ws.sources.priority_sources:
        try:
            content = fetch(src.fetch_url)
            if src.kind == "rss":
                entries = read_feed(src, content)
            elif src.kind == "sitemap":
                entries = read_sitemap(src, content)
            else:
                text = page_text(content, src.url)[:MAX_PAGE_CHARS]
                if len(text) < MIN_PAGE_CHARS:
                    check.notes.append(f"Source has almost no text (likely built with JavaScript): "
                                       f"{src.name} ({src.url}). Find an RSS feed or data URL for it.")
                    continue
                text_hash = hashlib.sha1(text.encode()).hexdigest()
                if state.page_hash(src.url) == text_hash:
                    log.info("%s: unchanged since last check", src.name)
                    continue
                entries, digest = read_page(src, content, llm)
                check.page_hashes[src.url] = digest
        except Exception as e:
            msg = f"Source failed: {src.name} ({src.fetch_url}): {type(e).__name__}: {e}"[:300]
            log.warning(msg)
            check.notes.append(msg)
            continue

        fresh = [e for e in entries
                 if e.key not in seen and (e.published is None or e.published >= cutoff)]
        log.info("%s: %d entries, %d new", src.name, len(entries), len(fresh))
        check.entries += fresh
    return check
