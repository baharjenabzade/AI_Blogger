"""Google Trends: rising queries/topics and momentum comparison of 2-5 candidates.
Uses pytrends (free, unofficial, cached) with SerpAPI as fallback when a key is set."""

from __future__ import annotations

from ..models import TrendSignal
from ..workspace import Workspace


def compare_terms(ws: Workspace, terms: list[str]) -> list[TrendSignal]:
    raise NotImplementedError("Google Trends — Phase 2")
