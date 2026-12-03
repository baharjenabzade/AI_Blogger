"""Google Search Console (read-only: scope webmasters.readonly — cannot change anything).

Fetches query+page rows for a date window, which gives top queries, top pages and the
query->page mapping in one call. Search Console data lags ~3 days, so windows end 3 days ago.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from ..models import QueryStat
from ..workspace import Workspace
from .google_auth import load_credentials

SCOPES = ["https://www.googleapis.com/auth/webmasters.readonly"]
LAG_DAYS = 3
ROW_LIMIT = 5000


def _service(ws: Workspace):
    from googleapiclient.discovery import build

    creds = load_credentials(ws.profile.slug, "gsc", SCOPES)
    return build("searchconsole", "v1", credentials=creds, cache_discovery=False)


def fetch_queries(ws: Workspace, days: int, service=None) -> list[QueryStat]:
    """Rows of (query, page) for the last `days` days."""
    prop = ws.profile.integrations.search_console.property
    if not prop:
        raise ValueError("Set integrations.search_console.property in profile.yaml")
    end = date.today() - timedelta(days=LAG_DAYS)
    start = end - timedelta(days=days - 1)
    body = {"startDate": start.isoformat(), "endDate": end.isoformat(),
            "dimensions": ["query", "page"], "rowLimit": ROW_LIMIT}
    service = service or _service(ws)
    resp = service.searchanalytics().query(siteUrl=prop, body=body).execute()
    return [QueryStat(query=r["keys"][0], page=r["keys"][1], clicks=int(r.get("clicks", 0)),
                      impressions=int(r.get("impressions", 0)), ctr=float(r.get("ctr", 0.0)),
                      position=float(r.get("position", 0.0)))
            for r in resp.get("rows", [])]


def aggregate(rows: list[QueryStat], by: str = "query") -> list[QueryStat]:
    """Collapse query+page rows to per-query (or per-page) totals, best first."""
    groups: dict[str, list[QueryStat]] = defaultdict(list)
    for r in rows:
        groups[getattr(r, by)].append(r)
    out = []
    for key, rs in groups.items():
        imps = sum(r.impressions for r in rs)
        clicks = sum(r.clicks for r in rs)
        pos = sum(r.position * r.impressions for r in rs) / imps if imps else 0.0
        top = max(rs, key=lambda r: r.impressions)
        out.append(QueryStat(query=key if by == "query" else top.query,
                             page=key if by == "page" else top.page,
                             clicks=clicks, impressions=imps,
                             ctr=clicks / imps if imps else 0.0, position=round(pos, 1)))
    return sorted(out, key=lambda r: -r.impressions)
