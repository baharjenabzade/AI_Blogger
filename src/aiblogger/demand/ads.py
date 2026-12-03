"""Google Ads Keyword Planner (optional). The Ads API has no read-only OAuth scope:
connect with a Google user that has read-only access to the Ads account, and this module
only calls keyword-idea / reporting endpoints — never mutate operations."""

from __future__ import annotations

from ..models import KeywordIdea
from ..workspace import Workspace


def keyword_ideas(ws: Workspace, seeds: list[str]) -> list[KeywordIdea]:
    raise NotImplementedError("Google Ads keyword ideas — Phase 3")
