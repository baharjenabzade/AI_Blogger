"""Data passed between pipeline stages. Each stage reads and writes these, never raw dicts."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field


class Citation(BaseModel):
    url: str
    title: str = ""
    section: str = ""          # e.g. "IRPR s. 205(c)" or a page heading
    accessed: date = Field(default_factory=date.today)
    authority: str = "other"   # official | trusted | other


# ---------- Research ----------


class ResearchItem(BaseModel):
    title: str
    published: str = "unknown"   # keep as text: sources often give partial dates
    sources: list[Citation] = []
    impact: str = ""             # who is affected + why it matters


class ResearchBrief(BaseModel):
    created: datetime = Field(default_factory=datetime.now)
    items: list[ResearchItem] = []
    notes: list[str] = []        # sources that failed, steps skipped, conflicts found


# ---------- Demand ----------


class QueryStat(BaseModel):
    query: str
    clicks: int = 0
    impressions: int = 0
    ctr: float = 0.0
    position: float = 0.0
    page: str = ""


class KeywordIdea(BaseModel):
    keyword: str
    avg_monthly_searches: int | None = None
    competition: str | None = None
    bid_low: float | None = None
    bid_high: float | None = None


class TrendSignal(BaseModel):
    term: str
    rising_queries: list[str] = []
    rising_topics: list[str] = []
    momentum: float | None = None   # relative interest change, comparable across candidates


class DemandSummary(BaseModel):
    top_queries: list[QueryStat] = []         # most impressions, last 28 days
    quick_wins: list[QueryStat] = []          # avg position 4-20
    low_ctr_pages: list[QueryStat] = []       # high impressions, low CTR
    growing_queries: list[QueryStat] = []     # 28d vs 90d growth
    keyword_ideas: list[KeywordIdea] = []
    trends: list[TrendSignal] = []
    notes: list[str] = []                     # e.g. "Google Ads not connected"


# ---------- Topic selection ----------


class SubScores(BaseModel):
    recency: float = Field(ge=0, le=10)
    authority: float = Field(ge=0, le=10)
    impact: float = Field(ge=0, le=10)
    audience_demand: float = Field(ge=0, le=10)
    market_demand: float = Field(ge=0, le=10)
    content_gap: float = Field(ge=0, le=10)


class CandidateDraft(BaseModel):
    """A shortlisted topic before demand data exists. Its keywords feed the demand step."""

    title: str
    angle: str = ""
    seed_keywords: list[str] = Field(default_factory=list, min_length=1)
    research_items: list[str] = []      # titles of the research items it is based on
    is_part_two_of: str | None = None


class Shortlist(BaseModel):
    candidates: list[CandidateDraft] = Field(min_length=1)

    def demand_terms(self, max_terms: int = 5) -> list[str]:
        """Main keyword of each candidate, for comparing candidates in Trends/Ads."""
        return [c.seed_keywords[0] for c in self.candidates][:max_terms]

    def all_keywords(self) -> list[str]:
        return list(dict.fromkeys(k for c in self.candidates for k in c.seed_keywords))


class TopicCandidate(BaseModel):
    title: str
    angle: str = ""
    scores: SubScores
    reasons: dict[str, str] = {}
    is_part_two_of: str | None = None   # slug of the earlier post, if a "Part 2"
    primary_keyword: str = ""
    secondary_keywords: list[str] = []
    research_items: list[str] = []      # research brief items this topic is based on
    total: float = 0.0                  # filled in by scoring.rank()


class TopicBrief(BaseModel):
    chosen: TopicCandidate
    candidates: list[TopicCandidate]
    primary_keyword: str
    secondary_keywords: list[str] = []
    why_chosen: str = ""


# ---------- Writing ----------


class FAQ(BaseModel):
    question: str
    answer: str


class ImageAsset(BaseModel):
    path: str
    alt: str
    source_url: str = ""
    author: str = ""
    license: str = ""


class ChartAsset(BaseModel):
    path: str
    caption: str
    alt: str = ""


class Table(BaseModel):
    caption: str
    headers: list[str]
    rows: list[list[str]]


class SEOAssets(BaseModel):
    title: str
    meta_description: str
    slug: str
    primary_keyword: str
    secondary_keywords: list[str] = []
    internal_links: list[dict] = []   # {"anchor":..., "url":... or "PLACEHOLDER"}
    external_links: list[dict] = []


class BlogPost(BaseModel):
    title: str
    body_markdown: str               # hook -> summary -> CTA -> sections (FAQ kept separate)
    faqs: list[FAQ] = []
    tables: list[Table] = []
    charts: list[ChartAsset] = []
    images: list[ImageAsset] = []
    seo: SEOAssets | None = None
    citations: list[Citation] = []
    schema_jsonld: list[dict] = []
    published: date | None = None
    modified: date | None = None
    review_notes: list[str] = []      # fact-check findings for the human reviewer
