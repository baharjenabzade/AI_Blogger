"""Onboard a new company from its documents and stated goals.

The LLM reads the documents + goals and drafts profile.yaml and sources.yaml.
Suggested source URLs are checked over HTTP, because models invent URLs; unreachable ones
are kept but commented out. A person must review the draft before the first run.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from ..config import CompanyProfile, Settings, SourcesConfig
from ..knowledge.readers import read_text
from ..llm import LLM, render

log = logging.getLogger(__name__)

MAX_DOC_CHARS = 60_000  # keep the prompt inside free-tier context limits


class SuggestedSource(BaseModel):
    name: str
    url: str
    kind: Literal["rss", "sitemap", "page"] = "page"
    authority: Literal["official", "trusted", "other"] = "other"


class OnboardingDraft(BaseModel):
    industry_pack: str
    city: str = ""
    region: str = ""
    country: str = ""
    local_seo_terms: list[str] = []
    audience: str
    tone: str
    goals: list[str] = Field(min_length=1)
    services: list[str] = []
    cta_text: str
    forbidden_claims: list[str] = []
    content_pillars: list[str] = []
    seed_keywords: list[str] = []
    priority_sources: list[SuggestedSource] = []
    broad_search_queries: list[str] = []


PROMPT = """You are setting up an SEO blog-writing system for a company.
Company: $name
Website: $website
What the company says about its goals and agenda:
$goals

Available industry packs (pick the closest; "generic" if none fit): $packs

Read the company documents below and return JSON matching this schema:
$schema

Rules:
- Use only facts found in the documents or goals. Leave a field empty rather than guess.
- priority_sources: 5-12 news/update pages for this industry and region. Prefer official
  government or regulator sources (authority "official").
- seed_keywords: 10-20 high-intent searches potential customers would type.
- forbidden_claims: claims this industry must not make (e.g. guarantees of outcomes).

Documents:
$documents
"""


def _collect_documents(paths: list[Path]) -> str:
    parts, used = [], 0
    for p in paths:
        try:
            text = read_text(p).strip()
        except Exception as e:  # unreadable file: skip it, don't abort onboarding
            log.warning("Skipping %s: %s", p, e)
            continue
        text = text[: max(0, MAX_DOC_CHARS - used)]
        if text:
            parts.append(f"### {p.name}\n{text}")
            used += len(text)
        if used >= MAX_DOC_CHARS:
            log.warning("Documents truncated to %d characters for the prompt", MAX_DOC_CHARS)
            break
    return "\n\n".join(parts) or "(no documents provided)"


def url_reachable(url: str, timeout: float = 10.0) -> bool:
    import httpx

    try:
        r = httpx.get(url, timeout=timeout, follow_redirects=True,
                      headers={"User-Agent": "Mozilla/5.0 (compatible; aiblogger)"})
        return r.status_code < 400
    except httpx.HTTPError:
        return False


def draft_company(settings: Settings, llm: LLM, slug: str, name: str, goals: str,
                  docs: list[Path], website: str = "") -> OnboardingDraft:
    packs = sorted(p.name for p in settings.path("packs_dir").iterdir() if (p / "pack.yaml").exists())
    prompt = render(PROMPT, name=name, website=website or "(none)", goals=goals,
                    packs=", ".join(packs), schema=OnboardingDraft.model_json_schema(),
                    documents=_collect_documents(docs))
    draft = llm.complete_json(prompt, OnboardingDraft, role="reasoner")
    if draft.industry_pack not in packs:
        log.warning("Model chose unknown pack '%s'; using 'generic'", draft.industry_pack)
        draft.industry_pack = "generic"
    return draft


def write_company(settings: Settings, slug: str, name: str, website: str,
                  draft: OnboardingDraft, docs: list[Path], check_urls: bool = True) -> Path:
    dest = settings.path("companies_dir") / slug
    if dest.exists():
        raise FileExistsError(f"{dest} already exists")

    profile = CompanyProfile(
        slug=slug, name=name, website=website, industry_pack=draft.industry_pack,
        location={"city": draft.city, "region": draft.region, "country": draft.country},
        local_seo_terms=draft.local_seo_terms, audience=draft.audience, tone=draft.tone,
        goals=draft.goals, services=draft.services, cta={"text": draft.cta_text},
        compliance={"forbidden_claims": draft.forbidden_claims},
        content_pillars=draft.content_pillars, seed_keywords=draft.seed_keywords,
    )

    ok_sources, bad_sources = [], []
    for s in draft.priority_sources:
        (ok_sources if (not check_urls or url_reachable(s.url)) else bad_sources).append(s)
    sources = SourcesConfig(priority_sources=[s.model_dump() for s in ok_sources],
                            broad_search_queries=draft.broad_search_queries)

    (dest / "knowledge").mkdir(parents=True)
    for d in docs:
        shutil.copy2(d, dest / "knowledge" / d.name)

    header = "# DRAFT generated by `aiblogger onboard` — review every field before the first run.\n"
    profile_yaml = yaml.safe_dump(profile.model_dump(exclude={"llm"}, mode="json"),
                                  sort_keys=False, allow_unicode=True)
    (dest / "profile.yaml").write_text(header + profile_yaml, encoding="utf-8")

    sources_yaml = yaml.safe_dump(sources.model_dump(mode="json"), sort_keys=False, allow_unicode=True)
    if bad_sources:
        sources_yaml += "\n# Suggested sources that did not respond — check the URL, then move up:\n"
        for s in bad_sources:
            sources_yaml += f"#  - {{name: {s.name!r}, url: {s.url}, kind: {s.kind}, authority: {s.authority}}}\n"
    (dest / "sources.yaml").write_text(header + sources_yaml, encoding="utf-8")
    return dest
