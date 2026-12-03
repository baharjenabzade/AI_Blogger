"""Write the post in steps, enforcing the rules in code between LLM calls:

sources -> outline (+ table, chart, image searches) -> intro (hook, summary, CTA)
-> sections -> expand short sections until the word minimum is met -> FAQ -> images
-> SEO (+ alt text) -> JSON-LD -> fact-check -> validate

Every factual claim must cite a numbered source [n]. Sources are the research items the topic
is based on (their pages are fetched for detail) plus passages from the company's knowledge base.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from pydantic import BaseModel, Field

from ..llm import LLM, render
from ..models import FAQ, BlogPost, Citation, ResearchBrief, SEOAssets, Table, TopicBrief
from ..workspace import Workspace
from .schema import build_schema
from .validators import ValidationReport, validate_post, word_count

log = logging.getLogger(__name__)

MAX_SOURCES = 12
EXCERPT_CHARS = 2500
WORD_TARGET_FACTOR = 1.15     # aim above the minimum; models often undershoot
MAX_EXPAND_ROUNDS = 2


# ---------- sources ----------


@dataclass
class SourceDoc:
    n: int
    citation: Citation
    excerpt: str


def gather_sources(ws: Workspace, topic: TopicBrief, brief: ResearchBrief | None) -> list[SourceDoc]:
    from ..knowledge.retrieve import search, to_citation
    from ..research.sources import fetch, page_text

    docs: list[SourceDoc] = []
    seen: set[str] = set()

    # 1) Research items this topic came from — official sources first.
    citations: list[tuple[Citation, str]] = []
    if brief:
        wanted = {t.lower() for t in topic.chosen.research_items}
        items = [i for i in brief.items if not wanted or i.title.lower() in wanted] or brief.items[:3]
        for item in items:
            for c in item.sources:
                citations.append((c, f"{item.title}. {item.impact}"))
    citations.sort(key=lambda ci: {"official": 0, "trusted": 1}.get(ci[0].authority, 2))
    for c, fallback in citations:
        if c.url in seen or len(docs) >= MAX_SOURCES // 2 + 2:
            continue
        seen.add(c.url)
        try:
            excerpt = page_text(fetch(c.url), c.url)[:EXCERPT_CHARS]
        except Exception as e:
            log.warning("Could not fetch source %s: %s", c.url, e)
            excerpt = fallback
        docs.append(SourceDoc(len(docs) + 1, c, excerpt))

    # 2) Knowledge base passages (e.g. IRPA/IRPR sections).
    query = f"{topic.chosen.title} {topic.primary_keyword} {' '.join(topic.secondary_keywords[:5])}"
    for chunk in search(ws, query, k=MAX_SOURCES):
        if len(docs) >= MAX_SOURCES:
            break
        key = f"{chunk.url}#{chunk.section}"
        if key in seen:
            continue
        seen.add(key)
        cit = to_citation(chunk)
        cit.section = f"{chunk.section} ({chunk.version})"
        docs.append(SourceDoc(len(docs) + 1, cit, chunk.text[:EXCERPT_CHARS]))
    return docs


def format_sources(docs: list[SourceDoc]) -> str:
    if not docs:
        return "(no sources available — do not state specific facts; mark claims [UNVERIFIED])"
    return "\n\n".join(
        f"[{d.n}] {d.citation.title} — {d.citation.section}\nURL: {d.citation.url}\n"
        f"Authority: {d.citation.authority}\n{d.excerpt}" for d in docs)


# ---------- LLM output shapes ----------


class SectionPlan(BaseModel):
    heading: str
    key_points: list[str] = []
    subheadings: list[str] = []


class TablePlan(BaseModel):
    caption: str
    headers: list[str] = Field(min_length=2)
    rows: list[list[str]] = Field(min_length=1)
    after_section: int = 1


class ChartPlan(BaseModel):
    type: str
    title: str
    caption: str = ""
    labels: list[str]
    values: list[float] = []
    descriptions: list[str] = []
    unit: str = ""
    after_section: int = 2


class Outline(BaseModel):
    hook: str
    summary: str
    sections: list[SectionPlan] = Field(min_length=3)
    table: TablePlan
    chart: ChartPlan
    image_queries: list[str] = Field(min_length=1)


class FAQOut(BaseModel):
    faqs: list[FAQ]


class SEOOut(BaseModel):
    title: str
    meta_description: str
    slug: str
    internal_links: list[dict] = []
    external_links: list[dict] = []
    image_alts: list[str] = []


class FactIssue(BaseModel):
    claim: str
    problem: str
    source: str = ""


class FactCheckOut(BaseModel):
    issues: list[FactIssue] = []


# ---------- helpers ----------


def slugify(text: str, max_len: int = 70) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:max_len].rstrip("-")


def _has_kw(text: str, kw: str) -> bool:
    return kw.lower() in text.lower()


def ensure_keyword_h2(outline: Outline, kw: str) -> None:
    if not any(_has_kw(s.heading, kw) for s in outline.sections):
        first = outline.sections[0]
        first.heading = f"{kw[:1].upper()}{kw[1:]}: {first.heading}"


def _section_md(text: str, heading: str) -> str:
    text = text.strip()
    text = re.sub(r"^```(?:markdown)?\s*|\s*```$", "", text)
    if not text.lstrip().startswith("## "):
        text = f"## {heading}\n\n{text}"
    return text


def _cta(ws: Workspace) -> str:
    cta = ws.profile.cta
    return f"**{cta.text}**" + (f" [Book now]({cta.url})" if cta.url else "")


def _fix_seo(seo: SEOOut, kw: str, fallback_title: str) -> SEOOut:
    if not _has_kw(seo.title, kw):
        seo.title = f"{kw[:1].upper()}{kw[1:]}: {seo.title or fallback_title}"
    if not _has_kw(seo.meta_description, kw):
        seo.meta_description = f"{kw[:1].upper()}{kw[1:]}: {seo.meta_description}"
    if len(seo.meta_description) > 160:
        seo.meta_description = seo.meta_description[:157].rsplit(" ", 1)[0] + "..."
    seo.slug = slugify(seo.slug or seo.title)
    return seo


# ---------- main ----------


def write_post(ws: Workspace, llm: LLM, topic: TopicBrief, brief: ResearchBrief | None = None,
               assets_dir: Path | None = None) -> tuple[BlogPost, ValidationReport]:
    from ..visuals.charts import ChartSpec, render_chart
    from ..visuals.images import find_images

    p, pack, rules = ws.profile, ws.pack, ws.profile.writing
    kw = topic.primary_keyword
    assets_dir = assets_dir or (ws.output_dir / slugify(topic.chosen.title) / "assets")
    writing_rules = "\n".join(f"- {r}" for r in pack.writing_rules)

    docs = gather_sources(ws, topic, brief)
    sources_text = format_sources(docs)
    log.info("Writing with %d sources", len(docs))

    # Outline
    part_two = ""
    if topic.chosen.is_part_two_of:
        part_two = (f"This is Part 2 of the earlier post '{topic.chosen.is_part_two_of}'. Add new angles, "
                    "examples and deeper guidance; do not repeat the earlier post's points.")
    outline = llm.complete_json(render(
        pack.prompt("outline"), company_name=p.name, location=str(p.location), topic=topic.chosen.title,
        angle=topic.chosen.angle, primary_keyword=kw, secondary_keywords=", ".join(topic.secondary_keywords),
        tone=p.tone, part_two_note=part_two, local_terms=", ".join(p.local_seo_terms),
        writing_rules=writing_rules, schema=Outline.model_json_schema(), sources=sources_text),
        Outline, role="writer")
    ensure_keyword_h2(outline, kw)
    headings = [s.heading for s in outline.sections]

    # Sections
    per_section = int(rules.min_body_words * WORD_TARGET_FACTOR / len(outline.sections))
    outline_text = "\n".join(f"- {h}" for h in headings)
    sections: list[str] = []
    for s in outline.sections:
        text = llm.complete(render(
            pack.prompt("section"), heading=s.heading, company_name=p.name, topic=topic.chosen.title,
            primary_keyword=kw, tone=p.tone, target_words=per_section,
            subheadings=", ".join(s.subheadings) or "-", key_points="; ".join(s.key_points) or "-",
            writing_rules=writing_rules, sources=sources_text, outline=outline_text), role="writer")
        sections.append(_section_md(text, s.heading))

    intro = f"{outline.hook.strip()}\n\n{outline.summary.strip()}\n\n{_cta(ws)}"

    def body() -> str:
        return "\n\n".join([intro, *sections])

    # Expand until the minimum is met
    for _ in range(MAX_EXPAND_ROUNDS):
        missing = rules.min_body_words - word_count(body())
        if missing <= 0:
            break
        shortest = sorted(range(len(sections)), key=lambda i: word_count(sections[i]))[:2]
        for i in shortest:
            target = word_count(sections[i]) + missing // len(shortest) + 80
            sections[i] = _section_md(llm.complete(render(
                pack.prompt("expand"), target_words=target, section=sections[i], sources=sources_text,
                other_headings=", ".join(h for j, h in enumerate(headings) if j != i)), role="writer"),
                headings[i])

    # Table + chart placeholders (replaced by the exporter)
    t, c = outline.table, outline.chart
    t_idx = min(max(t.after_section, 1), len(sections)) - 1
    c_idx = min(max(c.after_section, 1), len(sections)) - 1
    sections[t_idx] += "\n\n[[TABLE:0]]"
    sections[c_idx] += "\n\n[[CHART:0]]"
    width = len(t.headers)
    table = Table(caption=t.caption, headers=t.headers,
                  rows=[(r + [""] * width)[:width] for r in t.rows])
    chart_type = "timeline" if c.type.lower().startswith("time") else "bar"
    chart = render_chart(ChartSpec(type=chart_type, title=c.title, caption=c.caption, labels=c.labels,
                                   values=c.values, descriptions=c.descriptions, unit=c.unit),
                         assets_dir / "chart-1.png")

    # FAQ
    faq = llm.complete_json(render(
        pack.prompt("faq"), n_faq=max(rules.min_faq, 4), topic=topic.chosen.title, company_name=p.name,
        queries=", ".join(topic.secondary_keywords[:10]), schema=FAQOut.model_json_schema(),
        sources=sources_text), FAQOut, role="writer")

    # Images
    queries = outline.image_queries + [f"{p.location.city} {kw}".strip(), p.location.city or kw]
    images = find_images([q for q in queries if q], assets_dir, rules.images.max)
    if len(images) < rules.images.min:
        log.warning("Only %d images found (need %d)", len(images), rules.images.min)

    post = BlogPost(title=topic.chosen.title, body_markdown=body(), faqs=faq.faqs, tables=[table],
                    charts=[chart], images=images, citations=[d.citation for d in docs],
                    published=date.today(), modified=date.today())

    # SEO + alt text
    image_list = "\n".join(f"{i + 1}. {img.alt}" for i, img in enumerate(images)) or "(none)"
    seo_out = llm.complete_json(render(
        pack.prompt("seo"), company_name=p.name, location=str(p.location), primary_keyword=kw,
        local_terms=", ".join(p.local_seo_terms), schema=SEOOut.model_json_schema(),
        post=post.body_markdown[:12000], images=image_list), SEOOut, role="fast")
    seo_out = _fix_seo(seo_out, kw, topic.chosen.title)
    for img, alt in zip(images, seo_out.image_alts):
        if alt.strip():
            img.alt = alt.strip()
    allowed = {d.citation.url for d in docs}
    post.seo = SEOAssets(
        title=seo_out.title, meta_description=seo_out.meta_description, slug=seo_out.slug,
        primary_keyword=kw, secondary_keywords=topic.secondary_keywords,
        internal_links=seo_out.internal_links,
        external_links=[l for l in seo_out.external_links if l.get("url") in allowed]
        or [{"anchor": d.citation.title, "url": d.citation.url} for d in docs if d.citation.authority == "official"][:5])
    post.title = post.seo.title
    chart.alt = f"{chart.caption} — {p.location.city or p.location.country}".strip(" —")
    post.schema_jsonld = build_schema(post, p)

    # Fact-check (findings go to the reviewer; they don't block export by themselves)
    try:
        fc = llm.complete_json(render(pack.prompt("fact_check"), schema=FactCheckOut.model_json_schema(),
                                      sources=sources_text, post=post.body_markdown), FactCheckOut,
                               role="reasoner")
        post.review_notes = [f"{i.claim} — {i.problem}" + (f" (source {i.source})" if i.source else "")
                             for i in fc.issues]
    except Exception as e:
        post.review_notes = [f"Fact-check step failed: {e}"]

    report = validate_post(post, p)
    if post.review_notes:
        report.warnings.append(f"Fact-check flagged {len(post.review_notes)} claim(s); see review notes.")
    return post, report
