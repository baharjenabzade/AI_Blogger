"""Phase 1 stages with a fake LLM and no network."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from docx import Document

from aiblogger.config import Source
from aiblogger.knowledge import justice_laws
from aiblogger.knowledge.ingest import chunk_text
from aiblogger.knowledge.retrieve import search_store, section_refs
from aiblogger.knowledge.store import KnowledgeStore
from aiblogger.memory.history import BlogHistory, PostRecord
from aiblogger.models import (CandidateDraft, Citation, DemandSummary, QueryStat, ResearchBrief,
                              ResearchItem, Shortlist)
from aiblogger.research import sources as src_mod
from aiblogger.workspace import Workspace

XML = b"""<?xml version="1.0"?>
<Regulation xmlns:lims="http://justice.gc.ca/lims" lims:current-date="2026-11-12"><Body>
<Heading level="1"><TitleText>Work Permits</TitleText></Heading>
<Section><MarginalNote>Canadian interests</MarginalNote><Label>205</Label>
<Text>A work permit may be issued under section 200 to a foreign national who intends to perform work that</Text>
<Paragraph><Label>(a)</Label><Text>would create significant benefits for Canadians;</Text></Paragraph>
<HistoricalNote>SOR/2014-1</HistoricalNote></Section>
<Section><Label>206</Label><Text>[Repealed, SOR/2020-1]</Text></Section>
<Heading level="1"><TitleText>Students</TitleText></Heading>
<Section><MarginalNote>Study permits</MarginalNote><Label>216</Label>
<Text>An officer shall issue a study permit to a foreign national if the student meets requirements.</Text></Section>
</Body></Regulation>"""

PAGE = "https://laws-lois.justice.gc.ca/eng/regulations/sor-2002-227/"


class FakeLLM:
    """Answers by response schema; plain completions return a long cited section."""

    def __init__(self, answers: dict):
        self.answers, self.prompts = answers, []

    def complete_json(self, prompt, schema, role="fast", system=None):
        self.prompts.append((schema.__name__, prompt))
        ans = self.answers[schema.__name__]
        return schema.model_validate(ans(prompt) if callable(ans) else ans)

    def complete(self, prompt, role="fast", system=None, json_mode=False):
        self.prompts.append(("text", prompt))
        heading = prompt.split('Start with the line "## ', 1)[-1].split('"', 1)[0] if "## " in prompt else "Section"
        return f"## {heading}\n\n" + ("The new rule applies to applicants in Vancouver BC [1]. " * 40)


# ---------- knowledge ----------


def test_justice_laws_parse():
    chunks = justice_laws.parse(XML, "IRPR", PAGE)
    assert [c.label for c in chunks] == ["205", "216"]          # repealed section skipped
    c = chunks[0]
    assert c.section == "IRPR s. 205 (Canadian interests)"
    assert c.url.endswith("/eng/regulations/SOR-2002-227/section-205.html")
    assert c.version == "current to 2026-11-12"
    assert "(a) would create" in c.text and "SOR/2014-1" not in c.text
    assert "Work Permits" in c.text and "Students" in chunks[1].text
    assert justice_laws.xml_url(PAGE) == "https://laws-lois.justice.gc.ca/eng/XML/SOR-2002-227.xml"


def test_generic_chunker_tracks_headings():
    text = "Our Services\n\nWe help families sponsor parents.\n\nPricing\n\nConsultations cost $150."
    chunks = chunk_text(text, "about.md", "file:///about.md", "v1")
    assert [c.section for c in chunks] == ["about.md > Our Services", "about.md > Pricing"]


def test_retrieval_bm25_and_section_refs(tmp_path):
    store = KnowledgeStore(tmp_path)
    store.build(justice_laws.parse(XML, "IRPR", PAGE), model_name=None)  # keyword-only
    assert search_store(store, "study permit requirements", k=1)[0].label == "216"
    assert search_store(store, "what does R205 say", k=1)[0].label == "205"
    assert section_refs("see s. 205 and section 12") == {"205", "12"}


# ---------- sources + brief ----------

ATOM = f"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>New draw announced</title><link href="https://x.ca/new"/>
<updated>{date.today().isoformat()}T10:00:00-05:00</updated><summary>Details</summary></entry>
<entry><title>Old news</title><link href="https://x.ca/old"/>
<updated>2020-01-01T10:00:00-05:00</updated></entry></feed>""".encode()


def test_parse_date_formats():
    assert src_mod.parse_date("Posted November 28, 2026") == date(2026, 11, 28)
    assert src_mod.parse_date("28 November 2026") == date(2026, 11, 28)
    assert src_mod.parse_date("Sept. 3, 2026") == date(2026, 9, 3)
    assert src_mod.parse_date("2026-02-30") is None
    assert src_mod.parse_date("unknown") is None


def test_check_sources_filters_old_and_seen(tmp_path, monkeypatch):
    ws = Workspace.load("ansari-immigration")
    ws.sources.priority_sources = [
        Source(name="Feed", url="https://x.ca", kind="rss", authority="official"),
        Source(name="Page", url="https://p.ca/news", kind="page", authority="official"),
    ]
    html = (b"<html><main><p>" + b"Program news and updates. " * 15 +
            b"</p><a href='/d1'>Draw 1 results</a> November 30, 2026</main></html>")
    monkeypatch.setattr(src_mod, "fetch", lambda url, timeout=45.0: ATOM if "x.ca" in url else html)
    llm = FakeLLM({"_PageItems": {"items": [{"title": "Draw 1 results", "url": "https://p.ca/d1",
                                             "published": date.today().isoformat()}]}})
    state = src_mod.SourceState(tmp_path / "s.db")

    check = src_mod.check_priority_sources(ws, llm, 45, state)
    assert sorted(e.title for e in check.entries) == ["Draw 1 results", "New draw announced"]
    assert "Draw 1 results <https://p.ca/d1>" in llm.prompts[0][1]  # links inline for the LLM
    state.commit(check)

    llm.prompts.clear()
    again = src_mod.check_priority_sources(ws, llm, 45, state)
    assert again.entries == []          # seen
    assert llm.prompts == []            # unchanged page -> no LLM call


def test_failed_source_becomes_note(monkeypatch, tmp_path):
    ws = Workspace.load("ansari-immigration")
    ws.sources.priority_sources = [Source(name="NB", url="https://nb.ca", kind="page")]

    def boom(url, timeout=45.0):
        raise RuntimeError("403 Forbidden")

    monkeypatch.setattr(src_mod, "fetch", boom)
    check = src_mod.check_priority_sources(ws, FakeLLM({}), 45, src_mod.SourceState(tmp_path / "s.db"))
    assert check.entries == [] and "NB" in check.notes[0]


def test_js_only_page_becomes_note(monkeypatch, tmp_path):
    ws = Workspace.load("ansari-immigration")
    ws.sources.priority_sources = [Source(name="PEI", url="https://pei.ca", kind="page")]
    monkeypatch.setattr(src_mod, "fetch", lambda url, timeout=45.0: b"<main>Loading...</main>")
    llm = FakeLLM({})
    check = src_mod.check_priority_sources(ws, llm, 45, src_mod.SourceState(tmp_path / "s.db"))
    assert "JavaScript" in check.notes[0] and llm.prompts == []


def test_brief_maps_ids_and_drops_unknown():
    from aiblogger.research.brief import summarize

    ws = Workspace.load("ansari-immigration")
    e = src_mod.RawEntry(Source(name="IRCC", url="https://c.ca", authority="official"),
                         "Cap", "https://c.ca/cap", date.today())
    llm = FakeLLM({"_Out": {"items": [
        {"title": "Study cap", "source_ids": [1, 7], "impact": "Students"},
        {"title": "Invented", "source_ids": [9]},
    ]}})
    items = summarize(ws, llm, [e])
    assert [i.title for i in items] == ["Study cap"]
    assert [c.url for c in items[0].sources] == ["https://c.ca/cap"]
    assert items[0].sources[0].authority == "official"


# ---------- topics ----------


def _scores(**kw):
    base = dict(recency=5, authority=5, impact=5, audience_demand=5, market_demand=5, content_gap=5)
    return {**base, **kw}


def test_select_topic_penalises_used_keyword(tmp_path):
    from aiblogger.topics.select import select_topic

    ws = Workspace.load("ansari-immigration")
    history = BlogHistory(tmp_path / "h.db")
    history.add(PostRecord(title="Old", primary_keyword="express entry draw", slug="old"))
    shortlist = Shortlist(candidates=[CandidateDraft(title="EE draw", seed_keywords=["express entry draw"]),
                                      CandidateDraft(title="Study cap", seed_keywords=["study permit cap"])])
    llm = FakeLLM({"_ScoredOut": {"candidates": [
        {"index": 1, "scores": _scores(content_gap=9, recency=7), "primary_keyword": "express entry draw"},
        {"index": 2, "scores": _scores(recency=6), "primary_keyword": "study permit cap",
         "secondary_keywords": ["study permit 2026"]},
        {"index": 9, "scores": _scores(), "primary_keyword": "ignored"},
    ], "why": "Big impact."}})
    brief = select_topic(ws, llm, shortlist, DemandSummary(notes=["Search Console not connected."]), history)
    assert brief.chosen.title == "Study cap"
    assert brief.primary_keyword == "study permit cap"
    ee = next(c for c in brief.candidates if c.title == "EE draw")
    assert ee.scores.content_gap == 2.0 and "already used" in ee.reasons["content_gap"]
    assert "Search Console not connected." in llm.prompts[0][1]


def test_gsc_aggregate():
    from aiblogger.demand.gsc import aggregate

    rows = [QueryStat(query="bc pnp", page="/a", clicks=5, impressions=100, position=4),
            QueryStat(query="bc pnp", page="/b", clicks=5, impressions=300, position=8)]
    q = aggregate(rows)[0]
    assert (q.impressions, q.clicks, q.position, q.page) == (400, 10, 7.0, "/b")


# ---------- writer + export ----------


def _topic():
    from aiblogger.models import SubScores, TopicBrief, TopicCandidate

    chosen = TopicCandidate(title="Study permit cap 2026", angle="What changes for BC students",
                            scores=SubScores(**_scores()), primary_keyword="study permit cap",
                            secondary_keywords=["study permit 2026", "pal letter"],
                            research_items=["Study cap"], total=5)
    return TopicBrief(chosen=chosen, candidates=[chosen], primary_keyword="study permit cap",
                      secondary_keywords=chosen.secondary_keywords, why_chosen="Top score.")


WRITER_ANSWERS = {
    "Outline": {
        "hook": "Thousands of students face new limits.", "summary": "IRCC set a new cap.",
        "sections": [{"heading": h} for h in ["What changed", "Who is affected", "How to apply",
                                               "Common mistakes", "Next steps"]],
        "table": {"caption": "Key dates", "headers": ["Date", "Change"], "rows": [["Jan 2026", "Cap starts"]],
                  "after_section": 1},
        "chart": {"type": "timeline", "title": "Timeline", "labels": ["Jan 2026", "Mar 2026"],
                  "descriptions": ["Cap announced", "Cap in force"], "after_section": 2},
        "image_queries": ["Vancouver campus", "study desk"],
    },
    "FAQOut": {"faqs": [{"question": f"Question {i}?", "answer": "Answer [1]."} for i in range(4)]},
    "SEOOut": {"title": "Study Permit Cap 2026 for BC Students",
               "meta_description": "The study permit cap changes how BC students apply in 2026: who is affected, "
                                   "key dates, and next steps from a Vancouver immigration firm.",
               "slug": "Study Permit Cap 2026!", "internal_links": [{"anchor": "Study permits", "url": "PLACEHOLDER"}],
               "external_links": [{"anchor": "IRCC", "url": "https://c.ca/cap"}, {"anchor": "x", "url": "https://bad.example"}],
               "image_alts": ["Students on a Vancouver BC campus", "Desk with study permit forms in BC"]},
    "FactCheckOut": {"issues": [{"claim": "Thousands", "problem": "Number not in sources"}]},
}


@pytest.fixture
def written(tmp_path, monkeypatch):
    from aiblogger.models import ImageAsset
    from aiblogger.writing import writer

    ws = Workspace.load("ansari-immigration")
    ws.settings.paths.data_dir = str(tmp_path / "data")       # empty knowledge base
    ws.settings.paths.output_dir = str(tmp_path / "out")
    monkeypatch.setattr(src_mod, "fetch", lambda url, timeout=45.0: b"<main>Official cap details.</main>")

    def fake_images(queries, out_dir, n):
        from PIL import Image
        out_dir.mkdir(parents=True, exist_ok=True)
        imgs = []
        for i in range(2):
            path = out_dir / f"image-{i + 1}.jpg"
            Image.new("RGB", (60, 40), "white").save(path)
            imgs.append(ImageAsset(path=str(path), alt=queries[i], author="A", license="CC BY 4.0",
                                   source_url=f"https://commons.example/{i}"))
        return imgs

    monkeypatch.setattr("aiblogger.visuals.images.find_images", fake_images)
    brief = ResearchBrief(items=[ResearchItem(title="Study cap", published="2026-11-01", impact="Students",
                                              sources=[Citation(url="https://c.ca/cap", title="Cap",
                                                                section="IRCC news", authority="official")])])
    llm = FakeLLM(WRITER_ANSWERS)
    post, report = writer.write_post(ws, llm, _topic(), brief, tmp_path / "assets")
    return ws, post, report, brief, llm


def test_writer_produces_valid_post(written):
    ws, post, report, _, llm = written
    assert report.ok, report.errors
    assert post.seo.slug == "study-permit-cap-2026"
    assert [l["url"] for l in post.seo.external_links] == ["https://c.ca/cap"]   # invented link dropped
    assert post.images[0].alt == "Students on a Vancouver BC campus"
    assert "Study permit cap: What changed" in post.body_markdown                 # keyword forced into an H2
    assert "[[TABLE:0]]" in post.body_markdown and "[[CHART:0]]" in post.body_markdown
    assert post.body_markdown.index("Book a consultation") < post.body_markdown.index("## ")  # early CTA
    assert post.review_notes and "Number not in sources" in post.review_notes[0]
    assert "Official cap details." in llm.prompts[0][1]                             # fetched source used


def test_export_docx_contains_everything(written, tmp_path):
    from aiblogger.export.docx_export import export_docx

    ws, post, report, brief, _ = written
    out = export_docx(ws, post, _topic(), DemandSummary(notes=["Google Ads not connected."]), brief,
                      report.warnings, out_path=tmp_path / "post.docx")
    doc = Document(out)
    text = "\n".join(p.text for p in doc.paragraphs)
    for needed in ["Study Permit Cap 2026 for BC Students", "Frequently Asked Questions", "SEO Block",
                   "Sources", "Deliverables Summary", "Review Notes", "Schema Markup (JSON-LD)",
                   '"@type": "FAQPage"', "PLACEHOLDER", "Google Ads not connected."]:
        assert needed in text, needed
    assert len(doc.inline_shapes) == 3            # 2 images + 1 chart
    assert len(doc.tables) >= 4                   # post table, alt tags, credits, scores
    assert "[[TABLE" not in text and "[[CHART" not in text
