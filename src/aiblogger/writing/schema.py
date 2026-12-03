"""JSON-LD structured data (BlogPosting + FAQPage) generated from a finished post."""

from __future__ import annotations

from datetime import date

from ..config import CompanyProfile
from ..models import BlogPost


def blog_posting(post: BlogPost, profile: CompanyProfile) -> dict:
    published = (post.published or date.today()).isoformat()
    modified = (post.modified or post.published or date.today()).isoformat()
    seo = post.seo
    url = f"{profile.website.rstrip('/')}/{seo.slug}" if (profile.website and seo) else ""
    data = {
        "@context": "https://schema.org",
        "@type": "BlogPosting",
        "headline": seo.title if seo else post.title,
        "description": seo.meta_description if seo else "",
        "datePublished": published,
        "dateModified": modified,
        "author": {"@type": "Organization", "name": profile.name},
        "publisher": {"@type": "Organization", "name": profile.name},
        "keywords": ", ".join([seo.primary_keyword, *seo.secondary_keywords]) if seo else "",
    }
    if url:
        data["mainEntityOfPage"] = {"@type": "WebPage", "@id": url}
    if post.images:
        data["image"] = [i.source_url or i.path for i in post.images]
    return data


def faq_page(post: BlogPost) -> dict:
    return {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {
                "@type": "Question",
                "name": f.question,
                "acceptedAnswer": {"@type": "Answer", "text": f.answer},
            }
            for f in post.faqs
        ],
    }


def build_schema(post: BlogPost, profile: CompanyProfile) -> list[dict]:
    return [blog_posting(post, profile), faq_page(post)]
