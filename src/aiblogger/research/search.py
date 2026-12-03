"""Broader web search with a provider fallback chain (ddgs -> tavily -> serpapi)."""

from __future__ import annotations

from dataclasses import dataclass

from ..workspace import Workspace


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str
    published: str = "unknown"


def web_search(ws: Workspace, query: str) -> list[SearchResult]:
    raise NotImplementedError("Broad web search — Phase 2")
