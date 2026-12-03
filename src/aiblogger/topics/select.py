"""Topic selection in two steps, so demand data is fetched for real candidates:

1. shortlist_candidates: LLM proposes 3-5 candidates (with seed keywords) from the research
   brief and blog history. Falls back to a "Part 2" of a past post when nothing new exists.
2. select_topic: after the demand step, LLM scores each candidate 0-10 per criterion with
   reasons, and scoring.rank() applies the company's weights to pick the winner.
"""

from __future__ import annotations

import json
import logging

from pydantic import BaseModel

from ..llm import LLM, render
from ..memory.history import BlogHistory
from ..models import DemandSummary, ResearchBrief, Shortlist, SubScores, TopicBrief, TopicCandidate
from ..workspace import Workspace
from .scoring import rank

log = logging.getLogger(__name__)

DUPLICATE_GAP_CAP = 2.0   # content_gap ceiling when the keyword was already used


def _history_text(history: BlogHistory, limit: int = 60) -> str:
    posts = history.all()[:limit]
    if not posts:
        return "(no posts yet)"
    return "\n".join(f"- [{p.slug or '-'}] {p.title} | keyword: {p.primary_keyword} | "
                     f"{p.publish_date or 'undated'} | {p.summary[:150]}" for p in posts)


def _brief_text(brief: ResearchBrief) -> str:
    if not brief.items:
        return "(no new research items)" + ("\nNotes: " + "; ".join(brief.notes) if brief.notes else "")
    return "\n".join(
        f"- {i.title} (published {i.published}) — {i.impact} "
        f"[sources: {', '.join(c.section or c.url for c in i.sources)}]" for i in brief.items)


def _demand_text(d: DemandSummary) -> str:
    def rows(xs, n=15):
        return [f"{r.query} | pos {r.position} | imp {r.impressions} | ctr {r.ctr:.1%}" for r in xs[:n]]

    data = {
        "notes": d.notes,
        "top_queries": rows(d.top_queries),
        "quick_wins_pos_4_20": rows(d.quick_wins),
        "low_ctr_pages": [f"{r.page} | imp {r.impressions} | ctr {r.ctr:.1%}" for r in d.low_ctr_pages[:10]],
        "growing_queries": rows(d.growing_queries),
        "keyword_ideas": [f"{k.keyword} | {k.avg_monthly_searches}/mo | {k.competition}"
                          for k in d.keyword_ideas[:30]],
        "trends": [t.model_dump() for t in d.trends],
    }
    return json.dumps(data, indent=1, ensure_ascii=False)


def shortlist_candidates(ws: Workspace, llm: LLM, brief: ResearchBrief,
                         history: BlogHistory, n: int = 5) -> Shortlist:
    p = ws.profile
    prompt = render(
        ws.pack.prompt("shortlist"), company_name=p.name, industry=ws.pack.description or ws.pack.name,
        location=str(p.location), goals="; ".join(p.goals), content_pillars=", ".join(p.content_pillars) or "-",
        seed_keywords=", ".join(p.seed_keywords) or "-", n_candidates=n,
        schema=Shortlist.model_json_schema(), research_brief=_brief_text(brief),
        history=_history_text(history))
    shortlist = llm.complete_json(prompt, Shortlist, role="reasoner")
    for c in shortlist.candidates:
        if c.is_part_two_of and history.get(c.is_part_two_of) is None:
            log.warning("Shortlist referenced unknown post '%s'; clearing", c.is_part_two_of)
            c.is_part_two_of = None
    shortlist.candidates = shortlist.candidates[:n]
    return shortlist


class _Scored(BaseModel):
    index: int                       # position in the shortlist, starting at 1
    scores: SubScores
    reasons: dict[str, str] = {}
    primary_keyword: str
    secondary_keywords: list[str] = []


class _ScoredOut(BaseModel):
    candidates: list[_Scored]
    why: str = ""                    # short explanation for the top candidate


def select_topic(ws: Workspace, llm: LLM, shortlist: Shortlist, demand: DemandSummary,
                 history: BlogHistory) -> TopicBrief:
    numbered = "\n".join(
        f"{i}. {c.title} — {c.angle} | seed keywords: {', '.join(c.seed_keywords)}"
        + (f" | Part 2 of {c.is_part_two_of}" if c.is_part_two_of else "")
        for i, c in enumerate(shortlist.candidates, 1))
    prompt = render(
        ws.pack.prompt("topic_brief"), company_name=ws.profile.name, goals="; ".join(ws.profile.goals),
        high_intent_modifiers=", ".join(ws.pack.high_intent_modifiers),
        schema=_ScoredOut.model_json_schema(), shortlist=numbered, demand=_demand_text(demand),
        history=_history_text(history))
    out = llm.complete_json(prompt, _ScoredOut, role="reasoner")

    used = history.keywords()
    candidates: list[TopicCandidate] = []
    for s in out.candidates:
        if not 1 <= s.index <= len(shortlist.candidates):
            continue
        draft = shortlist.candidates[s.index - 1]
        scores, reasons = s.scores, dict(s.reasons)
        if s.primary_keyword.lower() in used and not draft.is_part_two_of:
            scores = scores.model_copy(update={"content_gap": min(scores.content_gap, DUPLICATE_GAP_CAP)})
            reasons["content_gap"] = "Primary keyword already used in an earlier post. " + reasons.get("content_gap", "")
        candidates.append(TopicCandidate(
            title=draft.title, angle=draft.angle, scores=scores, reasons=reasons,
            is_part_two_of=draft.is_part_two_of, primary_keyword=s.primary_keyword,
            secondary_keywords=s.secondary_keywords, research_items=draft.research_items))
    if not candidates:
        raise ValueError("Topic scoring returned no valid candidates")

    ranked = rank(candidates, ws.profile.scoring_weights)
    best = ranked[0]
    why = f"Highest weighted score ({best.total}/10 of {len(ranked)} candidates). {out.why}".strip()
    return TopicBrief(chosen=best, candidates=ranked, primary_keyword=best.primary_keyword,
                      secondary_keywords=best.secondary_keywords, why_chosen=why)
