"""Combine priority-source items (and, from Phase 2, broad web search) into a Research Brief.

Steps: check priority sources -> broad search per seed query (if available) -> LLM groups
items into distinct updates, states impact, and trusts official sources on conflicts.
The model cites items by their [n] number (models mangle copied URLs), so every citation maps
back to a URL that was actually collected; unknown numbers are dropped.
"""

from __future__ import annotations

import logging
from datetime import date

from pydantic import BaseModel

from ..llm import LLM, render
from ..models import Citation, ResearchBrief, ResearchItem
from ..workspace import Workspace
from .sources import RawEntry, SourceState, check_priority_sources

log = logging.getLogger(__name__)

BATCH = 40          # entries per LLM call (keeps free-tier prompts small)
MAX_AGE_DAYS = 45


class _Item(BaseModel):
    title: str
    published: str = "unknown"
    source_ids: list[int] = []      # [n] numbers of the collected items used
    impact: str = ""


class _Out(BaseModel):
    items: list[_Item] = []


def _format(entries: list[RawEntry]) -> str:
    lines = []
    for i, e in enumerate(entries, 1):
        lines.append(
            f"[{i}] {e.title}\n    source: {e.source.name} (authority={e.source.authority})\n"
            f"    url: {e.url or e.source.url}\n    published: {e.published or 'unknown'}\n"
            f"    summary: {e.summary or '-'}")
    return "\n".join(lines)


def _web_entries(ws: Workspace) -> tuple[list[RawEntry], list[str]]:
    from ..config import Source
    from .search import web_search

    entries, notes = [], []
    for q in ws.sources.broad_search_queries:
        try:
            results = web_search(ws, q)
        except NotImplementedError:
            notes.append("Broad web search not enabled yet (Phase 2); priority sources only.")
            break
        except Exception as e:
            notes.append(f"Web search failed for '{q}': {e}"[:200])
            continue
        for r in results:
            src = Source(name=f"web: {r.url.split('/')[2] if '//' in r.url else r.url}",
                         url=r.url, authority="other")
            entries.append(RawEntry(src, r.title, r.url, None, r.snippet))
    return entries, notes


def summarize(ws: Workspace, llm: LLM, entries: list[RawEntry]) -> list[ResearchItem]:
    items: list[ResearchItem] = []
    template = ws.pack.prompt("research_brief")
    for start in range(0, len(entries), BATCH):
        batch = entries[start : start + BATCH]
        prompt = render(
            template, company_name=ws.profile.name, industry=ws.pack.description or ws.pack.name,
            location=str(ws.profile.location), audience=ws.profile.audience,
            today=date.today().isoformat(), max_age_days=MAX_AGE_DAYS,
            schema=_Out.model_json_schema(), items=_format(batch))
        out = llm.complete_json(prompt, _Out, role="fast")
        for it in out.items:
            cites = []
            for n in dict.fromkeys(it.source_ids):
                if not 1 <= n <= len(batch):
                    log.warning("Dropping unknown source number [%s] from brief", n)
                    continue
                e = batch[n - 1]
                cites.append(Citation(url=e.url or e.source.url, title=e.title, section=e.source.name,
                                      authority=e.source.authority))
            if cites:
                items.append(ResearchItem(title=it.title, published=it.published,
                                          sources=cites, impact=it.impact))
    return items


def build_research_brief(ws: Workspace, llm: LLM) -> ResearchBrief:
    state = SourceState(ws.data_dir / "sources.db")
    check = check_priority_sources(ws, llm, MAX_AGE_DAYS, state)
    web, web_notes = _web_entries(ws)
    entries = check.entries + web
    brief = ResearchBrief(notes=check.notes + web_notes)
    if not entries:
        brief.notes.append("No new items from any source since the last run.")
    else:
        brief.items = summarize(ws, llm, entries)
    state.commit(check)  # only after the brief succeeded
    return brief
