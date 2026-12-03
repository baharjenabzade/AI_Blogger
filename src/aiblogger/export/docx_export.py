"""Export the finished post to one .docx with everything needed to publish:

1. The post: title, body (headings, lists, links, citations), images, table, chart, FAQ
2. SEO block: keywords, title, meta description, slug, links, image alt tags
3. Sources (URL + section + date accessed) and image credits/licenses
4. Deliverables summary: chosen topic and why, candidate scores, demand signals, research brief
5. Review notes: fact-check findings and validation warnings
6. Schema markup (JSON-LD) to paste into the page
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

from ..models import BlogPost, DemandSummary, ResearchBrief, TopicBrief
from ..workspace import Workspace

IMAGE_WIDTH = Inches(6.0)
_INLINE = re.compile(r"(\*\*[^*]+\*\*|\*[^*]+\*|\[[^\]]+\]\([^)]+\))")
_PLACEHOLDER = re.compile(r"^\[\[(TABLE|CHART):(\d+)\]\]$")


# ---------- low-level helpers ----------


def add_hyperlink(paragraph, text: str, url: str):
    part = paragraph.part
    r_id = part.relate_to(url, RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), r_id)
    run = OxmlElement("w:r")
    props = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "1D4ED8")
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    props.append(color)
    props.append(underline)
    run.append(props)
    t = OxmlElement("w:t")
    t.text = text
    t.set(qn("xml:space"), "preserve")
    run.append(t)
    link.append(run)
    paragraph._p.append(link)


def add_inline(paragraph, text: str) -> None:
    """Add text with **bold**, *italic* and [link](url) formatting."""
    for part in _INLINE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            paragraph.add_run(part[2:-2]).bold = True
        elif part.startswith("[") and "](" in part:
            label, url = part[1:-1].split("](", 1)
            add_hyperlink(paragraph, label, url)
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            paragraph.add_run(part[1:-1]).italic = True
        else:
            paragraph.add_run(part)


def add_table(doc, headers: list[str], rows: list[list[str]], caption: str = ""):
    if caption:
        cap = doc.add_paragraph()
        cap.add_run(caption).bold = True
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Light Grid Accent 1"
    for i, h in enumerate(headers):
        cell = table.rows[0].cells[i]
        cell.text = ""
        cell.paragraphs[0].add_run(str(h)).bold = True
    for row in rows:
        cells = table.add_row().cells
        for i, value in enumerate(row[: len(headers)]):
            cells[i].text = str(value)
    doc.add_paragraph()
    return table


def add_picture(doc, path: str, caption: str = "", alt: str = "") -> None:
    if not Path(path).exists():
        doc.add_paragraph(f"[Missing image: {path}]")
        return
    doc.add_picture(path, width=IMAGE_WIDTH)
    pic_par = doc.paragraphs[-1]
    pic_par.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if alt:  # set the image's alt text (docPr descr) for accessibility/SEO reference
        for el in pic_par._p.iter(qn("wp:docPr")):
            el.set("descr", alt)
    if caption:
        cap = doc.add_paragraph()
        cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = cap.add_run(caption)
        run.italic = True
        run.font.size = Pt(9)
        run.font.color.rgb = RGBColor(0x6B, 0x72, 0x80)


def add_code(doc, text: str) -> None:
    for line in text.splitlines() or [""]:
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(0)
        run = p.add_run(line)
        run.font.name = "Consolas"
        run.font.size = Pt(8.5)


def add_kv(doc, label: str, value: str) -> None:
    p = doc.add_paragraph()
    p.add_run(f"{label}: ").bold = True
    p.add_run(value or "-")


# ---------- markdown body ----------


def _image_slots(markdown: str, n_images: int) -> dict[int, int]:
    """Spread images over the post: first after the intro, the rest after evenly spaced H2s.
    Returns {h2_index_before_which_to_insert: image_index}."""
    h2_count = len(re.findall(r"^## ", markdown, flags=re.M))
    if n_images == 0 or h2_count == 0:
        return {}
    slots = {0: 0}
    rest = n_images - 1
    for k in range(rest):
        slots[min(h2_count - 1, round((k + 1) * h2_count / (rest + 1)))] = k + 1
    return slots


def render_markdown(doc, markdown: str, post: BlogPost) -> None:
    slots = _image_slots(markdown, len(post.images))
    h2_seen = 0
    para: list[str] = []

    def flush():
        if para:
            add_inline(doc.add_paragraph(), " ".join(s.strip() for s in para))
            para.clear()

    for raw in markdown.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            flush()
            continue
        m = _PLACEHOLDER.match(stripped)
        if m:
            flush()
            kind, idx = m.group(1), int(m.group(2))
            if kind == "TABLE" and idx < len(post.tables):
                t = post.tables[idx]
                add_table(doc, t.headers, t.rows, t.caption)
            elif kind == "CHART" and idx < len(post.charts):
                c = post.charts[idx]
                add_picture(doc, c.path, c.caption, c.alt)
            continue
        if stripped.startswith("## "):
            flush()
            if h2_seen in slots:
                img = post.images[slots[h2_seen]]
                add_picture(doc, img.path, f"{img.alt} — Photo: {img.author}, {img.license.split(' (')[0]}", img.alt)
            h2_seen += 1
            doc.add_heading(stripped[3:].strip(), level=2)
        elif stripped.startswith("### "):
            flush()
            doc.add_heading(stripped[4:].strip(), level=3)
        elif stripped.startswith("#### "):
            flush()
            doc.add_heading(stripped[5:].strip(), level=4)
        elif re.match(r"^[-*+] ", stripped):
            flush()
            add_inline(doc.add_paragraph(style="List Bullet"), stripped[2:])
        elif re.match(r"^\d+[.)] ", stripped):
            flush()
            add_inline(doc.add_paragraph(style="List Number"), re.sub(r"^\d+[.)] ", "", stripped))
        elif stripped.startswith("> "):
            flush()
            add_inline(doc.add_paragraph(style="Intense Quote"), stripped[2:])
        elif stripped.startswith("|"):
            flush()
            doc.add_paragraph(stripped)  # stray markdown table row; kept as text
        else:
            para.append(stripped)
    flush()


# ---------- document ----------


def build_document(ws: Workspace, post: BlogPost, topic: TopicBrief,
                   demand: DemandSummary | None = None, brief: ResearchBrief | None = None,
                   warnings: list[str] | None = None) -> Document:
    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)
    seo = post.seo

    # 1. Post
    doc.add_heading(post.title, level=1)
    render_markdown(doc, post.body_markdown, post)
    if post.faqs:
        doc.add_heading("Frequently Asked Questions", level=2)
        for f in post.faqs:
            doc.add_heading(f.question, level=3)
            add_inline(doc.add_paragraph(), f.answer)

    # 2. SEO block
    doc.add_page_break()
    doc.add_heading("SEO Block", level=1)
    if seo:
        add_kv(doc, "Primary keyword", seo.primary_keyword)
        add_kv(doc, "Secondary keywords", ", ".join(seo.secondary_keywords))
        add_kv(doc, "SEO title", seo.title)
        add_kv(doc, "Meta description", f"{seo.meta_description} ({len(seo.meta_description)} chars)")
        add_kv(doc, "URL slug", f"/{seo.slug}")
        doc.add_heading("Internal link suggestions", level=3)
        for link in seo.internal_links or [{"anchor": "-", "url": "PLACEHOLDER"}]:
            url = link.get("url") or "PLACEHOLDER"
            label = " (PLACEHOLDER — replace with a real page)" if "PLACEHOLDER" in url.upper() else ""
            doc.add_paragraph(f"{link.get('anchor', '')} → {url}{label}", style="List Bullet")
        doc.add_heading("External authoritative links", level=3)
        for link in seo.external_links:
            p = doc.add_paragraph(style="List Bullet")
            add_hyperlink(p, link.get("anchor") or link.get("url", ""), link.get("url", ""))
    doc.add_heading("Image alt tags", level=3)
    add_table(doc, ["Image", "Alt text"],
              [[Path(i.path).name, i.alt] for i in post.images] +
              [[Path(c.path).name, c.alt] for c in post.charts])

    # 3. Sources + image credits
    doc.add_heading("Sources", level=1)
    for n, c in enumerate(post.citations, 1):
        p = doc.add_paragraph()
        p.add_run(f"[{n}] ").bold = True
        p.add_run(f"{c.title} — {c.section}. ")
        add_hyperlink(p, c.url, c.url)
        p.add_run(f" (accessed {c.accessed.isoformat()}; {c.authority})")
    doc.add_heading("Image credits and licenses", level=2)
    add_table(doc, ["File", "Author", "License", "Source"],
              [[Path(i.path).name, i.author, i.license, i.source_url] for i in post.images])
    doc.add_paragraph("Charts were created for this post from the cited sources; no license needed.")

    # 4. Deliverables summary
    doc.add_heading("Deliverables Summary", level=1)
    add_kv(doc, "Selected topic", topic.chosen.title)
    add_kv(doc, "Angle", topic.chosen.angle)
    if topic.chosen.is_part_two_of:
        add_kv(doc, "Continues", topic.chosen.is_part_two_of)
    add_kv(doc, "Why chosen", topic.why_chosen)
    doc.add_heading("Candidate scores (0-10)", level=3)
    crit = ["recency", "authority", "impact", "audience_demand", "market_demand", "content_gap"]
    add_table(doc, ["Topic", *[c.replace("_", " ") for c in crit], "Total"],
              [[c.title, *[f"{getattr(c.scores, k):g}" for k in crit], f"{c.total:g}"] for c in topic.candidates])
    if demand:
        doc.add_heading("Audience Demand Summary", level=3)
        for label, rows in (("Quick wins (position 4-20)", demand.quick_wins[:10]),
                            ("Growing queries", demand.growing_queries[:10])):
            if rows:
                doc.add_paragraph(label).runs[0].bold = True
                add_table(doc, ["Query", "Impressions", "Clicks", "CTR", "Position"],
                          [[r.query, r.impressions, r.clicks, f"{r.ctr:.1%}", r.position] for r in rows])
        if demand.low_ctr_pages:
            doc.add_paragraph("High-impression, low-CTR pages").runs[0].bold = True
            add_table(doc, ["Page", "Impressions", "CTR"],
                      [[r.page, r.impressions, f"{r.ctr:.1%}"] for r in demand.low_ctr_pages[:10]])
        for t in demand.trends:
            doc.add_paragraph(f"Trends — {t.term}: rising {', '.join(t.rising_queries[:8]) or '-'}",
                              style="List Bullet")
        for note in demand.notes:
            doc.add_paragraph(note, style="List Bullet")
    if brief:
        doc.add_heading("Research Brief", level=3)
        for item in brief.items:
            p = doc.add_paragraph(style="List Bullet")
            p.add_run(item.title).bold = True
            p.add_run(f" ({item.published}) — {item.impact} Sources: "
                      + ", ".join(c.section or c.url for c in item.sources))
        for note in brief.notes:
            doc.add_paragraph(note, style="List Bullet")

    # 5. Review notes
    notes = list(post.review_notes) + list(warnings or [])
    doc.add_heading("Review Notes (check before publishing)", level=1)
    if "[UNVERIFIED]" in post.body_markdown:
        notes.insert(0, "The post contains [UNVERIFIED] markers — confirm or remove those claims.")
    for n in notes or ["No issues flagged."]:
        doc.add_paragraph(n, style="List Bullet")

    # 6. Schema
    doc.add_heading("Schema Markup (JSON-LD)", level=1)
    doc.add_paragraph("Paste each block into the page inside <script type=\"application/ld+json\">.")
    for block in post.schema_jsonld:
        doc.add_heading(block.get("@type", "Schema"), level=3)
        add_code(doc, json.dumps(block, indent=2, ensure_ascii=False))
    return doc


def export_docx(ws: Workspace, post: BlogPost, topic: TopicBrief, demand: DemandSummary | None = None,
                brief: ResearchBrief | None = None, warnings: list[str] | None = None,
                out_path: Path | None = None) -> Path:
    slug = post.seo.slug if post.seo else "post"
    out_path = out_path or ws.output_dir / f"{date.today().isoformat()}-{slug}.docx"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    build_document(ws, post, topic, demand, brief, warnings).save(out_path)
    return out_path
