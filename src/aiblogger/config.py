"""Typed configuration: global settings, company profiles, sources and industry packs.

Everything company-specific is loaded from YAML, so adding a company never needs code changes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _read_yaml(path: Path) -> dict:
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


# ---------- Global settings ----------


class LLMSettings(BaseModel):
    roles: dict[str, str]
    fallbacks: list[str] = []
    temperature: float = 0.4
    max_retries: int = 2
    timeout_seconds: int = 120


class LLMOverride(BaseModel):
    """Per-company LLM changes. Only fields that are set replace the global value;
    `roles` is merged role by role."""

    roles: dict[str, str] | None = None
    fallbacks: list[str] | None = None
    temperature: float | None = None
    max_retries: int | None = None
    timeout_seconds: int | None = None

    def apply(self, base: LLMSettings) -> LLMSettings:
        data = base.model_dump()
        for key, value in self.model_dump(exclude_none=True).items():
            data[key] = {**data["roles"], **value} if key == "roles" else value
        return LLMSettings(**data)


class Paths(BaseModel):
    companies_dir: str = "companies"
    packs_dir: str = "packs"
    data_dir: str = "data"
    output_dir: str = "output"


class Settings(BaseModel):
    llm: LLMSettings
    embeddings: dict = Field(default_factory=lambda: {"model": "BAAI/bge-small-en-v1.5"})
    search: dict = Field(default_factory=lambda: {"providers": ["ddgs"], "max_results": 10})
    paths: Paths = Paths()
    root: Path = PROJECT_ROOT

    def path(self, name: str) -> Path:
        return self.root / getattr(self.paths, name)

    @classmethod
    def load(cls, root: Path = PROJECT_ROOT) -> "Settings":
        data = _read_yaml(root / "config" / "settings.yaml")
        return cls(**data, root=root)


# ---------- Company profile ----------


class Location(BaseModel):
    city: str = ""
    region: str = ""
    country: str = ""

    def __str__(self) -> str:
        return ", ".join(p for p in (self.city, self.region, self.country) if p)


class CTA(BaseModel):
    text: str
    url: str = ""


class Compliance(BaseModel):
    must_cite_key_facts: bool = True
    flag_uncertain_claims: bool = True
    official_sources_win_conflicts: bool = True
    forbidden_claims: list[str] = []
    never_output_personal_data: bool = True


class ImageRange(BaseModel):
    min: int = 2
    max: int = 4


class WritingRules(BaseModel):
    min_body_words: int = 1500
    min_faq: int = 3
    min_tables: int = 1
    min_charts: int = 1
    images: ImageRange = ImageRange()


class ScoringWeights(BaseModel):
    recency: float = 0.20
    authority: float = 0.15
    impact: float = 0.20
    audience_demand: float = 0.15
    market_demand: float = 0.15
    content_gap: float = 0.15

    @model_validator(mode="after")
    def _sum_to_one(self) -> "ScoringWeights":
        total = sum(self.model_dump().values())
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"scoring_weights must sum to 1.0 (got {total:.3f})")
        return self


class SearchConsoleCfg(BaseModel):
    enabled: bool = False
    property: str = ""


class GoogleAdsCfg(BaseModel):
    enabled: bool = False
    customer_id: str = ""
    geo: list[str] = []


class GoogleTrendsCfg(BaseModel):
    enabled: bool = True
    geo: str = ""


class Integrations(BaseModel):
    search_console: SearchConsoleCfg = SearchConsoleCfg()
    google_ads: GoogleAdsCfg = GoogleAdsCfg()
    google_trends: GoogleTrendsCfg = GoogleTrendsCfg()


class CompanyProfile(BaseModel):
    slug: str
    name: str
    industry_pack: str = "generic"
    website: str = ""
    location: Location = Location()
    local_seo_terms: list[str] = []
    audience: str = ""
    tone: str = "Clear and helpful."
    language: str = "en"
    goals: list[str] = []
    services: list[str] = []
    cta: CTA
    compliance: Compliance = Compliance()
    writing: WritingRules = WritingRules()
    scoring_weights: ScoringWeights = ScoringWeights()
    integrations: Integrations = Integrations()
    content_pillars: list[str] = []   # recurring themes the blog covers
    seed_keywords: list[str] = []     # starting keywords for research and demand
    llm: LLMOverride | None = None    # optional per-company override of Settings.llm

    @field_validator("slug")
    @classmethod
    def _slug_ok(cls, v: str) -> str:
        if not v or not all(c.isalnum() or c == "-" for c in v):
            raise ValueError("slug must be letters, digits and '-' only")
        return v


# ---------- Sources ----------


class Source(BaseModel):
    name: str
    url: str
    kind: Literal["rss", "sitemap", "page"] = "page"
    authority: Literal["official", "trusted", "other"] = "other"
    feed_url: str = ""   # for kind rss/sitemap: the feed to read, if not `url` itself

    @property
    def fetch_url(self) -> str:
        return self.feed_url or self.url


class KnowledgeDoc(BaseModel):
    name: str
    url: str = ""
    path: str = ""
    parser: str = "auto"  # auto | justice_laws | ...


class SourcesConfig(BaseModel):
    priority_sources: list[Source] = []
    broad_search_queries: list[str] = []
    knowledge_documents: list[KnowledgeDoc] = []


# ---------- Industry pack ----------


class Pack(BaseModel):
    name: str
    extends: str | None = None
    description: str = ""
    writing_rules: list[str] = []
    high_intent_modifiers: list[str] = []
    prompts: dict[str, str] = {}
    prompt_dirs: list[Path] = []  # resolved search order, most specific first

    def prompt(self, key: str) -> str:
        """Return the raw template text for a prompt key, falling back to parent packs."""
        filename = self.prompts.get(key, f"{key}.md")
        for d in self.prompt_dirs:
            p = d / filename
            if p.exists():
                return p.read_text(encoding="utf-8")
        raise FileNotFoundError(f"Prompt '{key}' not found in pack '{self.name}' or its parents")


def load_pack(name: str, packs_dir: Path) -> Pack:
    """Load a pack and merge it over its parents (child rules are appended, prompts override)."""
    data = _read_yaml(packs_dir / name / "pack.yaml")
    parent_name = data.get("extends")
    if parent_name:
        parent = load_pack(parent_name, packs_dir)
        data["writing_rules"] = parent.writing_rules + data.get("writing_rules", [])
        data["high_intent_modifiers"] = list(
            dict.fromkeys(parent.high_intent_modifiers + data.get("high_intent_modifiers", []))
        )
        data["prompts"] = {**parent.prompts, **(data.get("prompts") or {})}
        dirs = [packs_dir / name / "prompts", *parent.prompt_dirs]
    else:
        dirs = [packs_dir / name / "prompts"]
    data["prompt_dirs"] = dirs
    return Pack(**data)
