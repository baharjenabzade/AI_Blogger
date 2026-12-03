"""Hard checks on a finished post. The writer loops until these pass (or gives up and reports).

Code enforces the rules instead of trusting the model — this matters most with free models.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..config import CompanyProfile
from ..models import BlogPost


@dataclass
class ValidationReport:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def word_count(markdown: str) -> int:
    text = re.sub(r"```.*?```", " ", markdown, flags=re.S)   # code blocks
    text = re.sub(r"\[(\d+)\]", " ", text)                   # citation markers
    text = re.sub(r"\[\[[A-Z]+:\d+\]\]", " ", text)          # [[TABLE:0]] placeholders
    text = re.sub(r"[#*_>`|-]", " ", text)                   # markdown symbols
    return len(re.findall(r"\b[\w'’]+\b", text))


def h2_headings(markdown: str) -> list[str]:
    return [m.strip() for m in re.findall(r"^##\s+(.+)$", markdown, flags=re.M)]


def validate_post(post: BlogPost, profile: CompanyProfile) -> ValidationReport:
    r = ValidationReport()
    rules = profile.writing
    body = post.body_markdown

    n = word_count(body)
    if n < rules.min_body_words:
        r.errors.append(f"Body has {n} words; minimum is {rules.min_body_words}.")

    if len(post.faqs) < rules.min_faq:
        r.errors.append(f"{len(post.faqs)} FAQs; minimum is {rules.min_faq}.")
    if any(not f.answer.strip() for f in post.faqs):
        r.errors.append("At least one FAQ has an empty answer.")

    if len(post.tables) < rules.min_tables:
        r.errors.append(f"{len(post.tables)} tables; minimum is {rules.min_tables}.")
    if len(post.charts) < rules.min_charts:
        r.errors.append(f"{len(post.charts)} charts; minimum is {rules.min_charts}.")
    if not (rules.images.min <= len(post.images) <= rules.images.max):
        r.errors.append(f"{len(post.images)} images; need {rules.images.min}-{rules.images.max}.")
    for img in post.images:
        if not img.alt.strip():
            r.errors.append(f"Image {img.path} has no alt text.")
        if not img.license.strip():
            r.errors.append(f"Image {img.path} has no license note.")

    if post.seo is None:
        r.errors.append("SEO assets missing.")
    else:
        kw = post.seo.primary_keyword.lower()
        if kw not in post.seo.title.lower():
            r.errors.append("Primary keyword missing from title.")
        if kw not in post.seo.meta_description.lower():
            r.errors.append("Primary keyword missing from meta description.")
        if not any(kw in h.lower() for h in h2_headings(body)):
            r.errors.append("Primary keyword missing from every H2.")
        if kw not in body.lower():
            r.errors.append("Primary keyword missing from body.")
        if not 120 <= len(post.seo.meta_description) <= 160:
            r.warnings.append(f"Meta description is {len(post.seo.meta_description)} chars (aim 140-160).")

    if profile.compliance.must_cite_key_facts and not re.search(r"\[\d+\]", body):
        r.errors.append("No citations found in body.")
    if "[UNVERIFIED]" in body:
        r.warnings.append("Post contains [UNVERIFIED] claims — review before publishing.")

    lowered = body.lower()
    for claim in profile.compliance.forbidden_claims:
        if claim.lower() in lowered:
            r.errors.append(f"Forbidden claim present: '{claim}'.")

    types = {s.get("@type") for s in post.schema_jsonld}
    for needed in ("BlogPosting", "FAQPage"):
        if needed not in types:
            r.errors.append(f"{needed} JSON-LD schema missing.")

    return r
