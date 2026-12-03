"""Deterministic topic scoring. The LLM proposes 0-10 sub-scores with reasons;
this code applies the company's weights so rankings are consistent and explainable."""

from __future__ import annotations

from ..config import ScoringWeights
from ..models import TopicCandidate


def total_score(c: TopicCandidate, w: ScoringWeights) -> float:
    s = c.scores
    return round(
        s.recency * w.recency
        + s.authority * w.authority
        + s.impact * w.impact
        + s.audience_demand * w.audience_demand
        + s.market_demand * w.market_demand
        + s.content_gap * w.content_gap,
        3,
    )


def rank(candidates: list[TopicCandidate], w: ScoringWeights) -> list[TopicCandidate]:
    """Return candidates sorted best-first, with `total` filled in.
    Ties are broken by market_demand (Trends/Ads), as the spec asks."""
    for c in candidates:
        c.total = total_score(c, w)
    return sorted(candidates, key=lambda c: (c.total, c.scores.market_demand), reverse=True)
