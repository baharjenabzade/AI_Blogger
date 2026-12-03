"""License-safe images with attribution saved for every file.

Providers, in order: Wikimedia Commons (free, no key) -> Pexels / Unsplash (if a key is set
in .env). Only licenses that allow commercial use are accepted; the license, author and
source page are stored so the post can credit them.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

import httpx

from ..models import ImageAsset

log = logging.getLogger(__name__)

# Wikimedia's User-Agent policy requires real contact info (a URL or email); set it in .env.
UA = f"aiblogger/0.1 ({os.getenv('AIBLOGGER_CONTACT') or 'contact not set'})"
OK_LICENSES = re.compile(r"^(cc0|public domain|pd|cc[ -]by(-sa)?[ -]?\d)", re.I)


def _strip_html(s: str) -> str:
    return re.sub(r"<[^>]+>", "", s or "").strip()


def search_wikimedia(query: str, limit: int = 10) -> list[dict]:
    params = {
        "action": "query", "format": "json", "generator": "search", "gsrsearch": f"{query} filetype:bitmap",
        "gsrnamespace": 6, "gsrlimit": limit, "prop": "imageinfo",
        "iiprop": "url|extmetadata|mime", "iiurlwidth": 1600,
    }
    r = httpx.get("https://commons.wikimedia.org/w/api.php", params=params, timeout=30,
                  headers={"User-Agent": UA})
    r.raise_for_status()
    pages = sorted((r.json().get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
    out = []
    for p in pages:
        info = (p.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata", {})
        lic = _strip_html(meta.get("LicenseShortName", {}).get("value", ""))
        if info.get("mime") not in ("image/jpeg", "image/png") or not OK_LICENSES.match(lic):
            continue
        out.append({
            "download": info.get("thumburl") or info.get("url"),
            "source_url": info.get("descriptionurl", ""),
            "author": _strip_html(meta.get("Artist", {}).get("value", "")) or "Unknown",
            "license": lic + (f" ({meta['LicenseUrl']['value']})" if meta.get("LicenseUrl") else ""),
            "title": p.get("title", "").removeprefix("File:"),
        })
    return out


def search_pexels(query: str, limit: int = 10) -> list[dict]:
    key = os.getenv("PEXELS_API_KEY")
    if not key:
        return []
    r = httpx.get("https://api.pexels.com/v1/search", params={"query": query, "per_page": limit},
                  headers={"Authorization": key}, timeout=30)
    r.raise_for_status()
    return [{"download": p["src"]["large"], "source_url": p["url"], "author": p["photographer"],
             "license": "Pexels License (free commercial use, no attribution required)",
             "title": p.get("alt") or query} for p in r.json().get("photos", [])]


def search_unsplash(query: str, limit: int = 10) -> list[dict]:
    key = os.getenv("UNSPLASH_ACCESS_KEY")
    if not key:
        return []
    r = httpx.get("https://api.unsplash.com/search/photos", params={"query": query, "per_page": limit},
                  headers={"Authorization": f"Client-ID {key}"}, timeout=30)
    r.raise_for_status()
    return [{"download": p["urls"]["regular"], "source_url": p["links"]["html"],
             "author": p["user"]["name"],
             "license": "Unsplash License (free commercial use; credit appreciated)",
             "title": p.get("alt_description") or query} for p in r.json().get("results", [])]


PROVIDERS = [search_wikimedia, search_pexels, search_unsplash]


def _download(url: str, dest: Path) -> bool:
    try:
        r = httpx.get(url, timeout=60, follow_redirects=True, headers={"User-Agent": UA})
        r.raise_for_status()
        if not r.headers.get("content-type", "").startswith("image/"):
            return False
        dest.write_bytes(r.content)
        return True
    except httpx.HTTPError as e:
        log.warning("Image download failed %s: %s", url, e)
        return False


def find_images(queries: list[str], out_dir: Path, n: int) -> list[ImageAsset]:
    """One image per query (in order) until `n` images are saved. Alt text is filled later
    by the SEO step; here it holds the image title as a placeholder."""
    out_dir.mkdir(parents=True, exist_ok=True)
    images: list[ImageAsset] = []
    used: set[str] = set()
    for q in queries:
        if len(images) >= n:
            break
        for provider in PROVIDERS:
            try:
                results = provider(q)
            except Exception as e:
                log.warning("%s failed for '%s': %s", provider.__name__, q, e)
                continue
            pick = next((r for r in results if r["source_url"] not in used), None)
            if not pick:
                continue
            ext = ".png" if pick["download"].lower().split("?")[0].endswith(".png") else ".jpg"
            dest = out_dir / f"image-{len(images) + 1}{ext}"
            if _download(pick["download"], dest):
                used.add(pick["source_url"])
                images.append(ImageAsset(path=str(dest), alt=pick["title"], source_url=pick["source_url"],
                                         author=pick["author"], license=pick["license"]))
                break
    return images
