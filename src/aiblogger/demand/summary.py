"""Audience Demand Summary: turns raw GSC/Ads/Trends data into opportunities."""

from __future__ import annotations

from ..models import DemandSummary, QueryStat, Shortlist
from ..workspace import Workspace


def quick_wins(rows: list[QueryStat]) -> list[QueryStat]:
    """Queries ranking at average position 4-20: closest to page-one gains."""
    return sorted((r for r in rows if 4 <= r.position <= 20), key=lambda r: -r.impressions)


def low_ctr(rows: list[QueryStat], min_impressions: int = 100, max_ctr: float = 0.02) -> list[QueryStat]:
    """High-impression, low-CTR rows: candidates for refreshed posts."""
    return sorted((r for r in rows if r.impressions >= min_impressions and r.ctr <= max_ctr),
                  key=lambda r: -r.impressions)


def growing(last28: list[QueryStat], last90: list[QueryStat], min_growth: float = 1.2) -> list[QueryStat]:
    """Queries whose daily impressions in the last 28 days beat their 90-day daily average."""
    base = {r.query: r.impressions / 90 for r in last90}
    out = []
    for r in last28:
        b = base.get(r.query, 0)
        if b and (r.impressions / 28) / b >= min_growth:
            out.append(r)
    return out


def build_demand_summary(ws: Workspace, shortlist: Shortlist) -> DemandSummary:
    """Collect demand data for the shortlisted candidates' keywords.
    Disabled or unfinished integrations add a note instead of crashing."""
    s = DemandSummary()
    candidate_terms = shortlist.demand_terms()
    integ = ws.profile.integrations
    if integ.search_console.enabled:
        from .gsc import aggregate, fetch_queries
        try:
            rows28, rows90 = fetch_queries(ws, 28), fetch_queries(ws, 90)
        except Exception as e:
            s.notes.append(f"Search Console failed: {e}"[:300])
        else:
            q28, q90 = aggregate(rows28), aggregate(rows90)
            s.quick_wins = quick_wins(q28)[:30]
            s.low_ctr_pages = low_ctr(aggregate(rows28, by="page"))[:20]
            s.growing_queries = growing(q28, q90)[:30]
            s.top_queries = q28[:30]
    else:
        s.notes.append("Search Console not connected.")
    if integ.google_ads.enabled:
        from .ads import keyword_ideas
        try:
            s.keyword_ideas = keyword_ideas(ws, shortlist.all_keywords())
        except Exception as e:
            s.notes.append(f"Google Ads unavailable: {e}"[:300])
    else:
        s.notes.append("Google Ads not connected.")
    if integ.google_trends.enabled:
        from .trends import compare_terms
        try:
            s.trends = compare_terms(ws, candidate_terms)
        except Exception as e:
            s.notes.append(f"Google Trends unavailable: {e}"[:300])
    else:
        s.notes.append("Google Trends disabled.")
    return s
